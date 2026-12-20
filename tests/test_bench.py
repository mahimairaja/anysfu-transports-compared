"""bench.py's summary and serve_agent.py's loading, without any keys or network."""

from pathlib import Path

from bench import percentile, summarize, table
from serve_agent import agent_name, load_server

HERE = Path(__file__).resolve().parent.parent


def test_percentile() -> None:
    assert percentile([], 0.5) is None
    assert percentile([3, 1, 2], 0.5) == 2
    assert percentile(list(range(1, 101)), 0.95) == 95


def test_summarize_and_table() -> None:
    rows = [
        {
            "transport": "daily",
            "setup_ms": 900,
            "heard_ms": [800, 1000],
            "missed": 0,
            "error": "",
        },
        {
            "transport": "daily",
            "setup_ms": 1100,
            "heard_ms": [1200],
            "missed": 1,
            "error": "",
        },
        {
            "transport": "livekit",
            "setup_ms": None,
            "heard_ms": [],
            "missed": 5,
            "error": "no greeting",
        },
    ]
    s = summarize(rows)
    assert s["daily"]["runs"] == 2
    assert s["daily"]["heard_p50_ms"] == 1000
    assert s["daily"]["answered"] == "3/4"
    assert s["livekit"]["errors"] == 1
    assert s["livekit"]["heard_p50_ms"] is None
    out = table(s)
    assert "daily" in out and "3/4" in out


def test_load_demo_agent() -> None:
    server = load_server(HERE / "agent.py")
    assert agent_name(server) == "compared"


def test_load_needs_one_server(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("x = 1\n")
    try:
        load_server(bad)
    except SystemExit as e:
        assert "AgentServer" in str(e)
    else:
        raise AssertionError("expected SystemExit")


def test_transport_drops_and_csv(tmp_path, monkeypatch) -> None:
    import csv

    import bench

    log = (
        "noise\n"
        'x INFO call 1: ended, stats {"inbound": {"missing_packets": 3}, '
        '"outbound": {"late_frames": 2}}\n'
    )
    assert bench.transport_drops(log) == {"lost_packets": 3, "late_frames": 2}
    assert bench.transport_drops("no stats here") == {
        "lost_packets": None,
        "late_frames": None,
    }

    monkeypatch.setattr(bench, "CSV", tmp_path / "r.csv")
    row = {
        "at": "now",
        "transport": "cloudflare-webrtc",
        "agent": "agent.py",
        "setup_ms": 900,
        "heard_ms": [800, 1000],
        "missed": 1,
        "gaps": 2,
        "lost_packets": 3,
        "late_frames": 0,
        "call_s": 60.0,
        "cpu_s": 6.0,
        "cpu_s_per_min": 6.0,
        "rss_peak_mb": 300.0,
        "error": "",
    }
    bench.write_csv(row)
    bench.write_csv(row)
    rows = list(csv.DictReader((tmp_path / "r.csv").open()))
    assert (
        len(rows) == 2
        and rows[0]["answered"] == "2/3"
        and rows[0]["heard_ms"] == "800 1000"
    )

    s = summarize([row])["cloudflare-webrtc"]
    assert (s["dropouts"], s["cpu_s_per_min"], s["rss_peak_mb"]) == (6, 6.0, 300.0)
    assert "cloudflare-webrtc" in table({"cloudflare-webrtc": s})
