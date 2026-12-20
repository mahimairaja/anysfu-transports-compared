#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 24.04 server: uv, Caddy, Python deps for the bench.
# Expects both repos at ~/livekit-any-sfu and ~/anysfu-transports-compared (rsync), and
# ~/anysfu-transports-compared/.env with the keys. Runs the agent natively (no Docker).
set -euo pipefail
sudo apt-get update -q && sudo apt-get install -yq curl ca-certificates >/dev/null
curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
export PATH="$HOME/.local/bin:$PATH"
if ! command -v caddy >/dev/null; then
  curl -Ls "https://github.com/caddyserver/caddy/releases/download/v2.10.2/caddy_2.10.2_linux_amd64.tar.gz" \
    | sudo tar -xz -C /usr/local/bin caddy
  sudo setcap cap_net_bind_service=+ep /usr/local/bin/caddy
fi
cd ~/anysfu-transports-compared
uv sync --no-dev -q
uv run python -c "from livekit.plugins import silero; silero.VAD.load()" >/dev/null
echo ready
