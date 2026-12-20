"""Run any LiveKit agent file on one transport, without changing the file.

    python serve_agent.py path/to/agent.py livekit|cloudflare|daily

The file is imported (so its ``if __name__ == "__main__"`` block does not run) and its
``AgentServer`` is handed to the transport. bench.py starts this as a subprocess.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

from livekit.agents import AgentServer

TRANSPORTS = ("livekit", "cloudflare", "cloudflare-webrtc", "daily")


def load_server(path: str | Path) -> AgentServer:
    """Import an agent file and return its AgentServer (the module-level one)."""
    path = Path(path).resolve()
    sys.path.insert(0, str(path.parent))  # so the agent's own imports work
    # import it under its own name, so LiveKit's job processes (spawned, not forked) can
    # import it again to find the entrypoint and prewarm functions
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"can't import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    servers = [v for v in vars(module).values() if isinstance(v, AgentServer)]
    if len(servers) != 1:
        raise SystemExit(f"{path.name} needs exactly one module-level AgentServer")
    return servers[0]


def agent_name(server: AgentServer) -> str:
    """The name set with @server.rtc_session(agent_name=...), or "" for automatic dispatch."""
    return getattr(server, "_agent_name", "") or ""


def run(server: AgentServer, transport: str) -> None:
    if transport == "livekit":
        from livekit.agents import cli

        sys.argv = [sys.argv[0], "start"]
        cli.run_app(server)
    elif transport in ("cloudflare", "cloudflare-webrtc"):
        from livekit_any_sfu.transports import cloudflare

        # cloudflare: Cloudflare's WebSocket adapters. cloudflare-webrtc: the agent is a
        # WebRTC peer of the SFU itself (livekit-any-sfu's experimental CF_TRANSPORT=webrtc)
        os.environ["CF_TRANSPORT"] = (
            "webrtc" if transport == "cloudflare-webrtc" else "ws"
        )
        sys.argv = [sys.argv[0]]
        cloudflare.run_app(server)
    elif transport == "daily":
        from livekit_any_sfu.transports import daily

        sys.argv = [sys.argv[0], "--keep-room"]  # bench.py made the room and deletes it
        daily.run_app(server)
    else:
        raise SystemExit(f"transport must be one of {', '.join(TRANSPORTS)}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(
            "usage: python serve_agent.py path/to/agent.py livekit|cloudflare|cloudflare-webrtc|daily"
        )
    server = load_server(
        sys.argv[1]
    )  # the agent file may load a .env with phone settings
    if os.environ.get("BENCH_NO_PHONE"):
        for key in [
            k
            for k in os.environ
            if k.startswith(("CF_SIP_", "DAILY_PHONE_", "TWILIO_"))
        ]:
            del os.environ[key]
    run(server, sys.argv[2])
