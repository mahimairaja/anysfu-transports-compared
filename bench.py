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
- drop-outs: unanswered lines, quiet gaps of 300 ms or more inside an agent utterance
  (heard by the robot), and lost packets or late frames the transport reported
- cpu s/min: CPU seconds the agent process (and its job processes) used per call minute
- peak MB: the agent process tree's peak memory during a call

Every call is also a row in results.csv. Transports: livekit, cloudflare (Cloudflare's
WebSocket adapters), cloudflare-webrtc (the agent as a WebRTC peer of the SFU), daily.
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
CSV = Path(__file__).with_name("results.csv")
CSV_FIELDS = [
    "at",
    "transport",
    "agent",
    "setup_ms",
    "heard_ms",
    "answered",
    "missed",
    "gaps",
    "lost_packets",
    "late_frames",
    "call_s",
    "cpu_s",
    "cpu_s_per_min",
    "rss_peak_mb",
    "error",
    "t_start",
    "t_end",
]
PHONE_PREFIXES = ("CF_SIP_", "DAILY_PHONE_", "TWILIO_")
NEEDS = {
    "livekit": ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"],
    "cloudflare": ["CF_APP_ID", "CF_APP_SECRET"],
    "cloudflare-webrtc": ["CF_APP_ID", "CF_APP_SECRET"],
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
            "dropouts": sum(
                r["missed"]
                + r.get("gaps", 0)
                + (r.get("lost_packets") or 0)
                + (r.get("late_frames") or 0)
                for r in rs
            ),
            "cpu_s_per_min": percentile(
                [r["cpu_s_per_min"] for r in rs if r.get("cpu_s_per_min") is not None],
                0.5,
            ),
            "rss_peak_mb": max((r.get("rss_peak_mb") or 0 for r in rs), default=None),
        }
    return out


def table(summary: dict[str, dict]) -> str:
    def f(v: float | None) -> str:
        return "-" if v is None else f"{v:.0f}"

    def g(v: float | None) -> str:
        return "-" if v is None else f"{v:.1f}"

    header = (
        f"{'transport':<18}{'runs':>5}{'setup ms':>10}{'heard p50':>11}{'heard p95':>11}"
        f"{'answered':>10}{'overlaps':>10}{'drop-outs':>11}{'cpu s/min':>11}{'peak MB':>9}"
        f"{'errors':>8}"
    )
    lines = [header]
    for t, s in summary.items():
        lines.append(
            f"{t:<18}{s['runs']:>5}{f(s['setup_p50_ms']):>10}{f(s['heard_p50_ms']):>11}"
            f"{f(s['heard_p95_ms']):>11}{s['answered']:>10}{s['overlaps']:>10}"
            f"{s['dropouts']:>11}{g(s['cpu_s_per_min']):>11}{f(s['rss_peak_mb']):>9}"
            f"{s['errors']:>8}"
        )
    return "\n".join(lines)


def transport_drops(log: str) -> dict:
    """Lost packets and late frames the transport reported for the call in ``log``.

    livekit-any-sfu transports log ``ended, stats {...}`` per call; LiveKit itself logs no
    such line, so these stay empty for it.
    """
    for line in reversed(log.splitlines()):
        if "ended, stats " in line:
            try:
                st = json.loads(line.split("ended, stats ", 1)[1])
            except ValueError:
                break
            return {
                "lost_packets": st.get("inbound", {}).get("missing_packets"),
                "late_frames": st.get("outbound", {}).get("late_frames"),
            }
    return {"lost_packets": None, "late_frames": None}


def write_csv(row: dict) -> None:
    import csv

    new = not CSV.exists()
    with CSV.open("a", newline="") as fh:
        w = csv.DictWriter(fh, CSV_FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        said = len(row["heard_ms"]) + row["missed"]
        w.writerow(
            {
                **row,
                "heard_ms": " ".join(str(h) for h in row["heard_ms"]),
                "answered": f"{len(row['heard_ms'])}/{said}",
            }
        )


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

    def _tree(self) -> list:
        import psutil

        try:
            p = psutil.Process(self.proc.pid)
            return [p, *p.children(recursive=True)]
        except psutil.Error:
            return []

    def cpu_by_pid(self) -> dict[int, float]:
        """CPU seconds used so far by the agent and each of its job processes."""
        import psutil

        out = {}
        for p in self._tree():
            try:
                t = p.cpu_times()
                out[p.pid] = t.user + t.system
            except psutil.Error:
                pass
        return out

    def rss_mb(self) -> float:
        import psutil

        total = 0
        for p in self._tree():
            try:
                total += p.memory_info().rss
            except psutil.Error:
                pass
        return total / 2**20

    def log_text(self) -> str:
        return (RESULTS.parent / ".bench" / f"agent-{self.transport}.log").read_text(
            errors="replace"
        )

    def __exit__(self, *_: object) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class RemoteAgent:
    """The agent is already running on another machine (``--remote``)."""

    def __enter__(self) -> RemoteAgent:  # noqa: PYI034
        return self

    def __exit__(self, *_: object) -> None:
        pass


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
    if transport.startswith("cloudflare"):
        env["PORT"] = str(args.port)

    async def one() -> dict:
        """One call, with the agent process's CPU and peak memory while it ran."""
        if args.remote:  # the agent runs elsewhere: deploy/join_metrics.py adds these
            t_start = time.time()
            row = await call_or_error()
            row.update(t_start=round(t_start, 2), t_end=round(time.time(), 2))
            return row
        log_at = len(agent.log_text())
        base, t0 = agent.cpu_by_pid(), time.monotonic()
        last = dict(base)  # a job process that exits keeps the CPU we last saw it use
        peak = 0.0

        async def sample() -> None:
            nonlocal peak
            while True:
                peak = max(peak, agent.rss_mb())
                last.update(agent.cpu_by_pid())
                await asyncio.sleep(0.5)

        sampler = asyncio.create_task(sample())
        try:
            row = await call_or_error()
        finally:
            sampler.cancel()
        await asyncio.sleep(2)  # let the agent finish the call and log its stats
        last.update(agent.cpu_by_pid())
        call_s = time.monotonic() - t0
        cpu = sum(v - base.get(pid, 0.0) for pid, v in last.items())
        row.update(
            call_s=round(call_s, 1),
            cpu_s=round(cpu, 2),
            cpu_s_per_min=round(cpu / call_s * 60, 2),
            rss_peak_mb=round(peak, 1),
            **transport_drops(agent.log_text()[log_at:]),
        )
        return row

    async def call_or_error() -> dict:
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
        else:  # cloudflare, cloudflare-webrtc: the same test page
            page = (
                (args.remote.rstrip("/") + "/")
                if args.remote
                else f"http://localhost:{args.port}/"
            )
            res = await call_cloudflare(robot, page_url=page)
        return {
            "mode": "bench",
            "transport": transport,
            "agent": Path(args.agent).name,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            **res.as_dict(),
        }

    rows = []
    try:
        with (
            RemoteAgent() if args.remote else Agent(args.agent, transport, env)
        ) as agent:
            if not args.remote:  # let it register, join or open its tunnel
                await asyncio.sleep(args.startup_s)
            print(f"{transport}: warm-up call", flush=True)
            await one()
            for n in range(args.runs):
                row = await one()
                rows.append(row)
                with RESULTS.open("a") as fh:
                    fh.write(json.dumps(row) + "\n")
                write_csv(row)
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
    ap.add_argument(
        "--remote",
        default="",
        help="the agent already runs elsewhere (deploy/run.sh): its https URL, for the "
        "Cloudflare test page; one transport per run",
    )
    args = ap.parse_args()

    transports = [t.strip() for t in args.transports.split(",") if t.strip()]
    for t in transports:
        if t not in TRANSPORTS:
            raise SystemExit(
                f"unknown transport {t!r}; pick from {', '.join(TRANSPORTS)}"
            )
        model_keys = (
            ["OPENAI_API_KEY"]
            if os.environ.get("MODELS") == "openai"
            else ["LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"]  # LiveKit Inference
        )
        missing = [k for k in [*NEEDS[t], *model_keys] if not os.environ.get(k)]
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
