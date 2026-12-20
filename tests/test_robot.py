"""The robot's timing logic, with a fake agent instead of a transport."""

import asyncio
import time

from robot import FRAME_BYTES, Robot, rms

LOUD = (8000).to_bytes(2, "little", signed=True) * (FRAME_BYTES // 2)
QUIET = b"\0" * FRAME_BYTES


async def speak(robot: Robot, seconds: float) -> None:
    """The fake agent talks for ``seconds``, then is quiet long enough to be done."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        robot.on_audio(LOUD, time.monotonic())
        await asyncio.sleep(0.005)
    end = time.monotonic() + robot.silence_s * 2
    while time.monotonic() < end:
        robot.on_audio(QUIET, time.monotonic())
        await asyncio.sleep(0.005)


def fast(lines: list[bytes], **kw) -> Robot:
    return Robot(lines, silence_s=0.03, reply_timeout_s=0.3, greeting_timeout_s=1, **kw)


def test_rms() -> None:
    assert rms(QUIET) == 0
    assert round(rms(LOUD)) == 8000


def test_heard_delay_and_setup() -> None:
    async def go():
        robot = fast([b"a", b"b"])
        connected = time.monotonic()

        async def agent() -> None:
            await asyncio.sleep(0.05)  # greeting comes 50 ms after joining
            await speak(robot, 0.02)

        async def play(_line: bytes) -> float:
            end = time.monotonic()
            asyncio.get_running_loop().call_later(
                0.1, lambda: asyncio.ensure_future(speak(robot, 0.02))
            )
            return end

        asyncio.ensure_future(agent())
        return await robot.run(play, connected)

    res = asyncio.run(go())
    assert res.error == ""
    assert res.missed == 0
    assert 40 <= res.setup_ms <= 120
    assert len(res.heard_ms) == 2
    assert all(90 <= h <= 200 for h in res.heard_ms)


def test_unanswered_line_counts_as_missed() -> None:
    async def go():
        robot = fast([b"a", b"b"])

        async def play(_line: bytes) -> float:
            return time.monotonic()  # the agent never answers

        asyncio.ensure_future(speak(robot, 0.02))
        return await robot.run(play, time.monotonic())

    res = asyncio.run(go())
    assert res.heard_ms == []
    assert res.missed == 2


def test_no_greeting() -> None:
    async def go():
        robot = Robot([b"a"], greeting_timeout_s=0.05)

        async def play(_line: bytes) -> float:
            return time.monotonic()

        return await robot.run(play, time.monotonic())

    res = asyncio.run(go())
    assert res.error == "no greeting"
    assert res.missed == 1


def test_gaps_inside_an_utterance() -> None:
    robot = Robot([b"a"], silence_s=0.7)
    loud, quiet = LOUD, QUIET
    t = 0.0
    for pcm, n in ((loud, 10), (quiet, 5), (loud, 10), (quiet, 20), (loud, 5)):
        for _ in range(n):
            robot.on_audio(pcm, t)
            t += 0.02
    # 5 quiet frames (100 ms) is a pause, 20 (400 ms) is a gap
    assert robot.gaps == 1
