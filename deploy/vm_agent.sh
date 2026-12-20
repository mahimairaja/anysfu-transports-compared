#!/usr/bin/env bash
# On the server: stop any running agent, then run it on one transport behind Caddy.
#   BENCH_HOST=1-2-3-4.sslip.io deploy/vm_agent.sh cloudflare
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
cd ~/anysfu-transports-compared
T="${1:?livekit | cloudflare | cloudflare-webrtc}"
pkill -f agent_side.py 2>/dev/null || true; sleep 3; pkill -9 -f serve_agent.py 2>/dev/null || true
mkdir -p .bench
pgrep -x caddy >/dev/null || (nohup caddy reverse-proxy --from "$BENCH_HOST" --to localhost:8080 \
  > .bench/caddy.log 2>&1 &)
set -a; . ./.env; set +a
export PUBLIC_URL="https://$BENCH_HOST" PORT=8080
nohup uv run python deploy/agent_side.py agent.py "$T" > .bench/side-$T.log 2>&1 &
echo "agent on $T"
