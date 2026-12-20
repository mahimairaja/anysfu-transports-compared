"""Benchmark any LiveKit agent on LiveKit, Cloudflare and Daily with a robot caller.

    uv run bench.py agent.py
    uv run bench.py path/to/your_agent.py --transports livekit,daily --runs 20

For each transport it starts your agent on it (serve_agent.py), then the robot calls it
``--runs`` times, says the same lines every time and times what it hears. One warm-up call
per transport is made first and not counted. Each call adds a line to results.jsonl, and a
table is printed at the end:

- setup: from the robot joining to the agent's greeting
- heard p50/p95: from the end of each robot line to the first agent audio it hears
- answered: lines the agent answered, out of lines said
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from robot import Robot, script_audio
from serve_agent import TRANSPORTS, agent_name, load_server

RESULTS = Path(__file__).with_name("results.jsonl")
PHONE_PREFIXES = ("CF_SIP_", "DAILY_PHONE_", "TWILIO_")
NEEDS = {
    "livekit": ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"],
    "cloudflare": ["CF_APP_ID", "CF_APP_SECRET"],
    "daily": ["DAILY_API_KEY"],
}


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, round(p * (len(s) - 1)))]


def summarize(rows: list[dict]) -> dict[str, dict]:
    """Per transport: runs, setup p50, heard p50/p95, answered/said."""
    out: dict[str, dict] = {}
    for t in TRANSPORTS:
        rs = [r for r in rows if r["transport"] == t]
        if not rs:
            continue
        all_heard = [h for r in rs for h in r["heard_ms"]]
        # below zero: the agent was already talking when the robot's line ended (it kept
        # going after a pause, or talked over the robot); counted, but not a delay
        heard = [h for h in all_heard if h >= 0]
        setups = [r["setup_ms"] for r in rs if r["setup_ms"] is not None]
        said = sum(len(r["heard_ms"]) + r["missed"] for r in rs)
        out[t] = {
            "runs": len(rs),
            "setup_p50_ms": percentile(setups, 0.5),
            "heard_p50_ms": percentile(heard, 0.5),
            "heard_p95_ms": percentile(heard, 0.95),
            "answered": f"{len(all_heard)}/{said}",
            "overlaps": len(all_heard) - len(heard),
            "errors": sum(1 for r in rs if r.get("error")),
        }
    return out


def table(summary: dict[str, dict]) -> str:
    def f(v: float | None) -> str:
        return "-" if v is None else f"{v:.0f}"

    header = (
        f"{'transport':<12}{'runs':>5}{'setup ms':>10}{'heard p50':>11}{'heard p95':>11}"
        f"{'answered':>10}{'overlaps':>10}{'errors':>8}"
    )
    lines = [header]
    for t, s in summary.items():
        lines.append(
            f"{t:<12}{s['runs']:>5}{f(s['setup_p50_ms']):>10}{f(s['heard_p50_ms']):>11}"
            f"{f(s['heard_p95_ms']):>11}{s['answered']:>10}{s['overlaps']:>10}{s['errors']:>8}"
        )
    return "\n".join(lines)


class Agent:
    """The agent under test, served on one transport in a subprocess."""

    def __init__(self, path: str, transport: str, env: dict[str, str]) -> None:
        self.path, self.transport, self.env = path, transport, env
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> Agent:  # noqa: PYI034
        here = Path(__file__).with_name("serve_agent.py")
        log = open(RESULTS.parent / ".bench" / f"agent-{self.transport}.log", "w")
        self.proc = subprocess.Popen(
            [sys.executable, str(here), self.path, self.transport],
            # without the phone settings, so a benchmark never repoints a phone number's
            # SIP webhook (Cloudflare) or answers calls (Daily)
            env={
                **{
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith(PHONE_PREFIXES)
                },
                **self.env,
                "BENCH_NO_PHONE": "1",
            },
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        return self

    def __exit__(self, *_: object) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()


async def run_transport(
    args: argparse.Namespace, transport: str, lines: list[bytes]
) -> list[dict]:
    from callers import call_cloudflare, call_daily, call_livekit

    name = args.agent_name or agent_name(load_server(args.agent))
    env: dict[str, str] = {}
    daily_room = None
    rest = None
    if transport == "daily":
        from livekit_any_sfu.transports.daily.api import DailyREST

        rest = DailyREST(os.environ["DAILY_API_KEY"])
        daily_room = await rest.create_room(ttl_s=3600)
        token = await rest.meeting_token(daily_room.name, user_name="robot")
        env["DAILY_ROOM_URL"] = daily_room.url
    if transport == "cloudflare":
        env["PORT"] = str(args.port)

    async def one() -> dict:
        try:
            return await call()
        except Exception as e:  # noqa: BLE001  # one failed call is a result, not the end of the run
            return {
                "mode": "bench",
                "transport": transport,
                "agent": Path(args.agent).name,
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "setup_ms": None,
                "heard_ms": [],
                "missed": len(lines),
                "error": repr(e)[:200],
            }

    async def call() -> dict:
        robot = Robot(lines)
        if transport == "livekit":
            res = await call_livekit(robot, agent_name=name)
        elif transport == "daily":
            res = await call_daily(robot, room_url=daily_room.url, token=token)
        else:
            res = await call_cloudflare(
                robot, page_url=f"http://localhost:{args.port}/"
            )
        return {
            "mode": "bench",
            "transport": transport,
            "agent": Path(args.agent).name,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            **res.as_dict(),
        }

    rows = []
    try:
        with Agent(args.agent, transport, env):
            await asyncio.sleep(
                args.startup_s
            )  # let it register, join or open its tunnel
            print(f"{transport}: warm-up call", flush=True)
            await one()
            for n in range(args.runs):
                row = await one()
                rows.append(row)
                with RESULTS.open("a") as fh:
                    fh.write(json.dumps(row) + "\n")
                print(
                    f"{transport}: run {n + 1}/{args.runs} {row['heard_ms']} {row['error']}",
                    flush=True,
                )
                await asyncio.sleep(args.gap_s)
    finally:
        if rest is not None:
            if daily_room is not None:
                await rest.delete_room(daily_room.name)
            await rest.aclose()
    return rows


async def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("agent", help="your agent file, with one module-level AgentServer")
    ap.add_argument("--transports", default=",".join(TRANSPORTS))
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument(
        "--agent-name", default="", help="for LiveKit dispatch; read from the file"
    )
    ap.add_argument("--port", type=int, default=8080, help="Cloudflare test page port")
    ap.add_argument("--startup-s", type=float, default=15.0)
    ap.add_argument("--gap-s", type=float, default=3.0)
    args = ap.parse_args()

    transports = [t.strip() for t in args.transports.split(",") if t.strip()]
    for t in transports:
        if t not in TRANSPORTS:
            raise SystemExit(
                f"unknown transport {t!r}; pick from {', '.join(TRANSPORTS)}"
            )
        missing = [k for k in [*NEEDS[t], "OPENAI_API_KEY"] if not os.environ.get(k)]
        if missing:
            raise SystemExit(f"{t}: set {', '.join(missing)} in .env")
    load_server(args.agent)  # fail early on a bad file
    RESULTS.with_name(".bench").mkdir(exist_ok=True)
    lines = await script_audio()
    rows = []
    try:
        for t in transports:
            rows += await run_transport(args, t, lines)
    finally:
        from callers import daily_deinit

        daily_deinit()
    print()
    print(table(summarize(rows)))


if __name__ == "__main__":
    asyncio.run(main())
