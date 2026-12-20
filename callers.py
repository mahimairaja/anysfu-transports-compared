"""The robot joins each transport the way a real user would, and hands audio to robot.py.

- LiveKit: a LiveKit room, with the livekit Python SDK (and an explicit dispatch when the
  agent has an agent_name).
- Daily: the Daily room bench.py created, with daily-python.
- Cloudflare: the transport's own test page in headless Chrome (Playwright). The page's
  microphone is replaced by the robot's lines and the agent's audio is measured in the page,
  so the browser's WebRTC stack is part of the measurement, as it is for a real user.

Each ``call`` runs one conversation and returns the robot's Result.
"""

from __future__ import annotations

import asyncio
import base64
import os
import time
import uuid
from typing import Any

from robot import FRAME_BYTES, SAMPLE_RATE, Result, Robot


async def call_livekit(robot: Robot, *, agent_name: str = "") -> Result:
    from livekit import api, rtc

    url = os.environ["LIVEKIT_URL"]
    key, secret = os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"]
    room_name = f"bench-{uuid.uuid4().hex[:8]}"
    token = (
        api.AccessToken(key, secret)
        .with_identity("robot")
        .with_grants(api.VideoGrants(room_join=True, room=room_name))
        .to_jwt()
    )
    room = rtc.Room()
    source = rtc.AudioSource(SAMPLE_RATE, 1)
    readers: list[asyncio.Task[None]] = []

    async def read(track: rtc.Track) -> None:
        stream = rtc.AudioStream(track, sample_rate=SAMPLE_RATE, num_channels=1)
        async for ev in stream:
            robot.on_audio(bytes(ev.frame.data), time.monotonic())

    @room.on("track_subscribed")
    def _on_track(track: rtc.Track, *_: Any) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            readers.append(asyncio.create_task(read(track)))

    async def play(pcm: bytes) -> float:
        for i in range(0, len(pcm), FRAME_BYTES):
            chunk = pcm[i : i + FRAME_BYTES].ljust(FRAME_BYTES, b"\0")
            await source.capture_frame(
                rtc.AudioFrame(chunk, SAMPLE_RATE, 1, FRAME_BYTES // 2)
            )
        await source.wait_for_playout()
        return time.monotonic()

    lk = api.LiveKitAPI(url, key, secret)
    try:
        await room.connect(url, token)
        connected = time.monotonic()
        track = rtc.LocalAudioTrack.create_audio_track("robot", source)
        await room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        )
        if agent_name:
            await lk.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(agent_name=agent_name, room=room_name)
            )
        return await robot.run(play, connected)
    finally:
        for t in readers:
            t.cancel()
        await room.disconnect()
        try:
            await lk.room.delete_room(api.DeleteRoomRequest(room=room_name))
        finally:
            await lk.aclose()


_daily_ready = False


def daily_init() -> None:
    """daily-python needs Daily.init() once per process before any CallClient."""
    global _daily_ready
    if not _daily_ready:
        from daily import Daily

        Daily.init()
        _daily_ready = True


def daily_deinit() -> None:
    """Call once at the end, after every CallClient is released."""
    global _daily_ready
    if _daily_ready:
        from daily import Daily

        Daily.deinit()
        _daily_ready = False


async def call_daily(robot: Robot, *, room_url: str, token: str) -> Result:
    from daily import CallClient, CustomAudioSource, CustomAudioTrack, EventHandler

    daily_init()

    loop = asyncio.get_running_loop()
    joined: asyncio.Future[Any] = loop.create_future()

    class Events(EventHandler):
        def on_participant_joined(self, participant: dict) -> None:
            loop.call_soon_threadsafe(listen, participant.get("id", ""))

    client = CallClient(event_handler=Events())
    mic = CustomAudioSource(SAMPLE_RATE, 1)
    mic_track = CustomAudioTrack(mic)

    def on_audio(_pid: str, audio: Any, _src: str) -> None:  # Daily's thread
        t = time.monotonic()
        loop.call_soon_threadsafe(robot.on_audio, bytes(audio.audio_frames), t)

    listening: set[str] = set()

    def listen(pid: str) -> None:
        if pid and pid != "local" and pid not in listening:
            listening.add(pid)
            client.set_audio_renderer(
                pid,
                on_audio,
                audio_source="microphone",
                sample_rate=SAMPLE_RATE,
                callback_interval_ms=20,
            )

    def on_join(data: Any, error: Any) -> None:
        loop.call_soon_threadsafe(lambda: joined.done() or joined.set_result(error))

    async def play(pcm: bytes) -> float:
        done: asyncio.Future[None] = loop.create_future()
        mic.write_frames(
            pcm,
            completion=lambda *_: loop.call_soon_threadsafe(
                lambda: done.done() or done.set_result(None)
            ),
        )
        await done  # Daily has taken the last frame
        return time.monotonic()

    client.join(
        room_url,
        meeting_token=token,
        client_settings={
            "inputs": {
                "camera": False,
                "microphone": {
                    "isEnabled": True,
                    "settings": {"customTrack": {"id": mic_track.id}},
                },
            },
            "publishing": {"camera": False, "microphone": True},
        },
        completion=on_join,
    )
    try:
        error = await asyncio.wait_for(joined, 30)
        if error:
            return Result(error=f"join failed: {error}")
        connected = time.monotonic()
        for pid in client.participants():
            listen(pid)
        return await robot.run(play, connected)
    finally:
        left: asyncio.Future[None] = loop.create_future()
        client.leave(
            completion=lambda *_: loop.call_soon_threadsafe(
                lambda: left.done() or left.set_result(None)
            )
        )
        try:
            await asyncio.wait_for(left, 10)
        finally:
            client.release()


# Injected before the test page's own script: the page's microphone becomes the robot's
# voice, and every remote audio track is measured every 20 ms.
CLOUDFLARE_INIT = """
(() => {
  const ctx = new AudioContext({ sampleRate: %(rate)d });
  const dest = ctx.createMediaStreamDestination();
  // a real mic is never digitally silent: a faint hum keeps RTP flowing, far below speech
  const hum = ctx.createOscillator(); const humGain = ctx.createGain();
  humGain.gain.value = 0.0005; hum.connect(humGain).connect(dest); hum.start();
  window.__robotCtx = ctx;
  navigator.mediaDevices.getUserMedia = async () => { await ctx.resume(); return dest.stream; };
  window.__robotPlay = (b64) => new Promise((resolve) => {
    const raw = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const s16 = new Int16Array(raw.buffer);
    const buf = ctx.createBuffer(1, s16.length, %(rate)d);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < s16.length; i++) ch[i] = s16[i] / 32768;
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(dest);
    src.onended = () => resolve(performance.now() / 1000);
    src.start();
  });
  const Real = window.RTCPeerConnection;
  window.RTCPeerConnection = function (...args) {
    const pc = new Real(...args);
    pc.addEventListener("track", (e) => {
      if (e.track.kind !== "audio") return;
      const ms = new MediaStream([e.track]);
      const el = new Audio(); el.muted = true; el.srcObject = ms;  // Chrome needs a sink
      const an = ctx.createAnalyser(); an.fftSize = 512;
      ctx.createMediaStreamSource(ms).connect(an);
      const data = new Float32Array(an.fftSize);
      setInterval(() => {
        an.getFloatTimeDomainData(data);
        let sum = 0;
        for (const v of data) sum += v * v;
        window.robotLevel(Math.sqrt(sum / data.length) * 32768, performance.now() / 1000);
      }, 20);
    });
    return pc;
  };
  window.RTCPeerConnection.prototype = Real.prototype;
})();
"""


async def call_cloudflare(robot: Robot, *, page_url: str) -> Result:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel=os.environ.get("BENCH_CHROME_CHANNEL", "chrome"),
            args=[
                "--autoplay-policy=no-user-gesture-required",
                "--use-fake-ui-for-media-stream",
            ],
        )
        try:
            page = await browser.new_page()

            def level(value: float, t: float) -> None:
                # a frame of the right loudness stands in for the 20 ms the page measured
                amp = int(min(value, 32767))
                robot.on_audio(amp.to_bytes(2, "little", signed=True) * 2, t)

            await page.expose_function("robotLevel", level)
            await page.add_init_script(CLOUDFLARE_INIT % {"rate": SAMPLE_RATE})
            await page.goto(page_url)
            connected = await page.evaluate(
                "performance.now() / 1000"
            )  # the user clicks Start
            await page.click("#start")
            try:
                await page.wait_for_function(
                    "!document.querySelector('#stop').disabled"
                    " || /error:/.test((document.querySelector('#log') || {}).innerText || '')",
                    timeout=30000,
                )
            except Exception:  # noqa: BLE001
                return Result(error="call did not start", missed=len(robot.lines))
            log = await page.evaluate(
                "(document.querySelector('#log') || {}).innerText || ''"
            )
            if "error:" in log:
                return Result(
                    error=log.split("error:", 1)[1].strip()[:200],
                    missed=len(robot.lines),
                )

            async def play(pcm: bytes) -> float:
                return await page.evaluate(
                    "(b) => window.__robotPlay(b)", base64.b64encode(pcm).decode()
                )

            try:
                return await robot.run(play, connected)
            finally:
                if await page.is_enabled(
                    "#stop"
                ):  # the page hangs up by itself on errors
                    await page.click("#stop")
                    # let the page finish hanging up (it tells the server) before closing
                    await page.wait_for_function(
                        "!document.querySelector('#start').disabled", timeout=10000
                    )
        finally:
            await browser.close()
