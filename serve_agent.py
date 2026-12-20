"""Run any LiveKit agent file on one transport, without changing the file.

    python serve_agent.py path/to/agent.py livekit|cloudflare|daily

The file is imported (so its ``if __name__ == "__main__"`` block does not run) and its
``AgentServer`` is handed to the transport. bench.py starts this as a subprocess.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from livekit.agents import AgentServer

TRANSPORTS = ("livekit", "cloudflare", "daily")


def load_server(path: str | Path) -> AgentServer:
    """Import an agent file and return its AgentServer (the module-level one)."""
    path = Path(path).resolve()
    sys.path.insert(0, str(path.parent))  # so the agent's own imports work
    spec = importlib.util.spec_from_file_location("bench_agent", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"can't import {path}")
    module = importlib.util.module_from_spec(spec)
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
    elif transport == "cloudflare":
        from livekit_any_sfu.transports import cloudflare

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
            "usage: python serve_agent.py path/to/agent.py livekit|cloudflare|daily"
        )
    run(load_server(sys.argv[1]), sys.argv[2])
