"""The robot caller's brain: the same questions every run, and the delay it actually hears.

It knows nothing about transports. A caller (callers.py) feeds it the agent's audio as it
arrives, with ``on_audio``, and gives it a ``play`` function that sends one line and returns
when that line has finished playing. For each line the robot:

1. waits until the agent has finished speaking (SILENCE_S of quiet after its audio)
2. plays the line
3. times from the end of the line to the first agent audio it hears: the heard delay,
   with the network both ways included

Audio is 16 kHz mono 16-bit PCM, in 20 ms frames.
"""

from __future__ import annotations

import array
import asyncio
import math
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

SAMPLE_RATE = 16000
FRAME_BYTES = SAMPLE_RATE // 50 * 2  # 20 ms of 16-bit mono

SCRIPT = [
    "Hi, what can you help me with?",
    "What's the weather usually like in Vancouver in December?",
    "Can you suggest a quick dinner I can make in fifteen minutes?",
    "How many minutes are there in a day?",
    "Thanks, that's all. Goodbye.",
]

GAP_S = 0.3
CACHE = Path(__file__).with_name(".bench") / "lines"


def rms(pcm: bytes) -> float:
    """Root mean square of 16-bit little-endian samples."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


@dataclass
class Result:
    setup_ms: int | None = (
        None  # caller connected to the agent's first audio (its greeting)
    )
    heard_ms: list[int] = field(default_factory=list)  # one per answered line
    missed: int = 0  # lines the agent never answered
    # quiet stretches of GAP_S or more inside one agent utterance (shorter than the
    # silence that ends it): lost audio the receiver concealed, or speech that came late
    gaps: int = 0
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "setup_ms": self.setup_ms,
            "heard_ms": self.heard_ms,
            "missed": self.missed,
            "gaps": self.gaps,
            "error": self.error,
        }


class Robot:
    def __init__(
        self,
        lines: list[bytes],
        *,
        rms_speech: float = 400.0,
        silence_s: float = 0.7,
        reply_timeout_s: float = 15.0,
        greeting_timeout_s: float = 60.0,
    ) -> None:
        self.lines = lines
        self.rms_speech = rms_speech
        self.silence_s = silence_s
        self.reply_timeout_s = reply_timeout_s
        self.greeting_timeout_s = greeting_timeout_s
        self.first_audio: float | None = None
        self._speaking = False
        self._quiet_since: float | None = None
        self._starts: list[float] = []  # when each agent utterance began
        self._audio = asyncio.Event()  # an utterance began
        self._done = asyncio.Event()  # an utterance ended (SILENCE_S of quiet)
        self.gaps = 0

    def on_audio(self, pcm: bytes, t: float) -> None:
        """Agent audio arrived at time ``t`` (same clock as ``play`` returns)."""
        if rms(pcm) >= self.rms_speech:
            if self.first_audio is None:
                self.first_audio = t
            if not self._speaking:
                self._speaking = True
                self._starts.append(t)
                self._audio.set()
            elif self._quiet_since is not None and t - self._quiet_since >= GAP_S:
                self.gaps += 1
            self._quiet_since = None
        elif self._speaking:
            self._quiet_since = self._quiet_since or t
            if t - self._quiet_since >= self.silence_s:
                self._speaking = False
                self._done.set()

    async def run(
        self, play: Callable[[bytes], Awaitable[float]], connected: float
    ) -> Result:
        """Talk through every line. ``connected`` is when the caller joined (same clock)."""
        res = Result()
        try:
            await asyncio.wait_for(self._done.wait(), self.greeting_timeout_s)
        except asyncio.TimeoutError:
            res.error = "no greeting"
            res.missed = len(self.lines)
            return res
        if self.first_audio is not None:
            res.setup_ms = round((self.first_audio - connected) * 1000)
        for line in self.lines:
            self._done.clear()
            self._audio.clear()
            self._starts.clear()
            end = await play(line)
            # an answer that began before the line ended counts too, as a negative delay:
            # the agent talked over the robot
            try:
                await asyncio.wait_for(self._audio.wait(), self.reply_timeout_s)
            except asyncio.TimeoutError:
                res.missed += 1
                continue
            res.heard_ms.append(round((self._starts[0] - end) * 1000))
            try:
                await asyncio.wait_for(self._done.wait(), 30)
            except asyncio.TimeoutError:
                pass
        res.gaps = self.gaps
        return res


async def script_audio(texts: list[str] = SCRIPT) -> list[bytes]:
    """16 kHz PCM for each line: made with OpenAI TTS once, then read from .bench/lines/."""
    out = []
    for i, text in enumerate(texts):
        path = CACHE / f"line{i}.pcm"
        if not path.exists():
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_bytes(await _tts(text))
        out.append(path.read_bytes())
    return out


async def _tts(text: str) -> bytes:
    import aiohttp
    from livekit import rtc

    async with (
        aiohttp.ClientSession() as http,
        http.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
            json={
                "model": "gpt-4o-mini-tts",
                "voice": "nova",
                "input": text,
                "response_format": "pcm",
            },
        ) as resp,
    ):
        resp.raise_for_status()
        pcm24 = await resp.read()  # 24 kHz mono s16le
    rs = rtc.AudioResampler(input_rate=24000, output_rate=SAMPLE_RATE, num_channels=1)
    frame = rtc.AudioFrame(
        data=pcm24,
        sample_rate=24000,
        num_channels=1,
        samples_per_channel=len(pcm24) // 2,
    )
    return b"".join(bytes(f.data) for f in [*rs.push(frame), *rs.flush()])
