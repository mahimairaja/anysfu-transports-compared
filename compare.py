"""Read results.jsonl and print the delay you hear and the cost of a call, per transport.

    uv run compare.py

Media prices change; set them from each provider's pricing page before you trust the cost
column. The model cost (STT, LLM, TTS) is the same on every transport, so it is left out.
"""

import json
import statistics
from collections import defaultdict
from pathlib import Path

# US dollars per participant-minute of media, from each provider's pricing page.
# None means "not filled in yet"; the cost column then shows a dash.
PRICE_PER_MIN: dict[str, float | None] = {
    "livekit": None,
    "cloudflare": None,
    "daily": None,
}
PARTICIPANTS = 2  # you and the agent


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, round(p * (len(values) - 1)))]


def main() -> None:
    path = Path("results.jsonl")
    if not path.exists():
        raise SystemExit("no results.jsonl yet: make a few calls first")
    calls: dict[str, list[dict]] = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if (
                row.get("mode") == "bench"
            ):  # bench.py's robot calls, summarized by bench.py
                continue
            calls[row["transport"]].append(row)

    print(
        f"{'transport':<12}{'calls':>6}{'turns':>7}{'p50 s':>8}{'p95 s':>8}{'avg min':>9}{'$ / call':>10}"
    )
    for name in ("livekit", "cloudflare", "daily"):
        rows = calls.get(name, [])
        delays = [d for r in rows for d in r["e2e_latency_s"]]
        minutes = statistics.mean(r["duration_s"] for r in rows) / 60 if rows else 0.0
        price = PRICE_PER_MIN.get(name)
        cost = (
            f"{minutes * PARTICIPANTS * price:.4f}"
            if price is not None and rows
            else "-"
        )
        p50 = f"{statistics.median(delays):.2f}" if delays else "-"
        p95 = f"{pct(delays, 0.95):.2f}" if delays else "-"
        print(
            f"{name:<12}{len(rows):>6}{len(delays):>7}{p50:>8}{p95:>8}{minutes:>9.1f}{cost:>10}"
        )


if __name__ == "__main__":
    main()
