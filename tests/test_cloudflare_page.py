"""The Cloudflare caller in a real headless Chrome, against a fake page (no keys, no network).

The fake page's agent greets with a tone and echoes each robot line 300 ms after it starts
over a WebRTC loopback. The lines are 200 ms long, so the robot should hear the answer about
100 ms after its line ends, plus the loopback's own latency.
"""

import asyncio
import shutil
from pathlib import Path

import pytest

from callers import call_cloudflare
from robot import SAMPLE_RATE, Robot

CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
pytestmark = pytest.mark.skipif(
    not CHROME.exists() and not shutil.which("google-chrome"),
    reason="needs Google Chrome",
)

TONE = (8000).to_bytes(2, "little", signed=True) * (SAMPLE_RATE // 5)  # 0.2 s, loud


def test_heard_delay_through_the_page() -> None:
    page = (Path(__file__).parent / "fake_page.html").resolve().as_uri()
    robot = Robot([TONE, TONE], silence_s=0.4, reply_timeout_s=5, greeting_timeout_s=10)
    res = asyncio.run(call_cloudflare(robot, page_url=page))
    assert res.error == ""
    assert res.missed == 0
    assert len(res.heard_ms) == 2
    assert all(80 <= h <= 600 for h in res.heard_ms), res.heard_ms
    assert res.setup_ms is not None
