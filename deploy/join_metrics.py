"""Add the server's CPU, memory and transport drops to calls the robot made remotely.

    uv run python deploy/join_metrics.py results.csv server-bench/ > results-joined.csv

``server-bench/`` is the .bench folder copied back from the server: agent-metrics-*.csv
(from agent_side.py) and agent-*.log. Each call's window is its t_start to t_end, plus a
few seconds for the agent to finish. Prints the bench table to stderr.
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench import CSV_FIELDS, summarize, table

TAIL_S = 5.0


def series(path: Path) -> list[tuple[float, float, float]]:
    with path.open() as fh:
        return [
            (float(r["t"]), float(r["cpu_s"]), float(r["rss_mb"]))
            for r in csv.DictReader(fh)
        ]


def ended_stats(log: Path) -> list[tuple[float, dict]]:
    """(unix time, stats) for each "ended, stats" line; log times are the server's UTC."""
    out = []
    for line in log.read_text(errors="replace").splitlines():
        if "ended, stats " not in line:
            continue
        try:
            at = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").replace(
                tzinfo=timezone.utc
            )
            out.append((at.timestamp(), json.loads(line.split("ended, stats ", 1)[1])))
        except ValueError:
            continue
    return out


def num(r: dict, k: str) -> float | None:
    return float(r[k]) if r.get(k) not in (None, "") else None


def main() -> None:
    results, server = Path(sys.argv[1]), Path(sys.argv[2])
    rows = list(csv.DictReader(results.open()))
    w = csv.DictWriter(sys.stdout, CSV_FIELDS)
    w.writeheader()
    summary_rows = []
    for r in rows:
        t = r["transport"]
        t0, t1 = float(r["t_start"]), float(r["t_end"]) + TAIL_S
        m = server / f"agent-metrics-{t}.csv"
        if m.exists():
            pts = [p for p in series(m) if t0 <= p[0] <= t1]
            if len(pts) >= 2:
                # a LiveKit job process exits at the end of its call and takes its CPU out of
                # the running total, so use the highest total seen in the window
                cpu = max(p[1] for p in pts) - pts[0][1]
                mins = (pts[-1][0] - pts[0][0]) / 60
                r["cpu_s"] = f"{cpu:.2f}"
                r["cpu_s_per_min"] = f"{cpu / mins:.2f}" if mins else ""
                r["rss_peak_mb"] = f"{max(p[2] for p in pts):.1f}"
                r["call_s"] = f"{pts[-1][0] - pts[0][0]:.1f}"
        log = server / f"agent-{t}.log"
        if log.exists():
            for at, st in ended_stats(log):
                if t0 <= at <= t1:
                    r["lost_packets"] = st.get("inbound", {}).get("missing_packets", "")
                    r["late_frames"] = st.get("outbound", {}).get("late_frames", "")
        w.writerow(r)
        heard = [int(h) for h in r["heard_ms"].split()] if r["heard_ms"] else []
        summary_rows.append(
            {
                "transport": t,
                "setup_ms": num(r, "setup_ms"),
                "heard_ms": heard,
                "missed": int(r["missed"] or 0),
                "gaps": int(r["gaps"] or 0),
                "lost_packets": int(num(r, "lost_packets") or 0),
                "late_frames": int(num(r, "late_frames") or 0),
                "cpu_s_per_min": num(r, "cpu_s_per_min"),
                "rss_peak_mb": num(r, "rss_peak_mb"),
                "error": r["error"],
            }
        )
    print(table(summarize(summary_rows)), file=sys.stderr)


if __name__ == "__main__":
    main()
