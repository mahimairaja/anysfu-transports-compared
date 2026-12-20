"""Run the agent on one transport and record its CPU and memory, on the server side.

    python deploy/agent_side.py agent.py cloudflare

The robot calls from another machine (bench.py --remote), so this side writes the agent
process tree's CPU seconds and memory every half second to
.bench/agent-metrics-<transport>.csv (unix time, cpu_s, rss_mb). join_metrics.py then
matches each call in results.csv to that series by time.
"""

from __future__ import annotations

import csv
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent.parent


def tree(pid: int) -> list[psutil.Process]:
    try:
        p = psutil.Process(pid)
        return [p, *p.children(recursive=True)]
    except psutil.Error:
        return []


def main() -> None:
    agent, transport = sys.argv[1], sys.argv[2]
    out = HERE / ".bench" / f"agent-metrics-{transport}.csv"
    out.parent.mkdir(exist_ok=True)
    log = open(HERE / ".bench" / f"agent-{transport}.log", "w")  # noqa: SIM115  # the agent's
    proc = subprocess.Popen(
        [sys.executable, str(HERE / "serve_agent.py"), agent, transport],
        env={**os.environ, "BENCH_NO_PHONE": "1"},
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    signal.signal(signal.SIGTERM, lambda *_: proc.send_signal(signal.SIGINT))
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t", "cpu_s", "rss_mb"])
        try:
            while proc.poll() is None:
                cpu = rss = 0.0
                for p in tree(proc.pid):
                    try:
                        c = p.cpu_times()
                        cpu += c.user + c.system
                        rss += p.memory_info().rss / 2**20
                    except psutil.Error:
                        pass
                w.writerow([f"{time.time():.2f}", f"{cpu:.2f}", f"{rss:.1f}"])
                fh.flush()
                time.sleep(0.5)
        except KeyboardInterrupt:
            proc.send_signal(signal.SIGINT)
            proc.wait(30)


if __name__ == "__main__":
    main()
