#!/usr/bin/env bash
# On the server: run the agent on one transport at a time, behind Caddy.
#
#   BENCH_HOST=203-0-113-7.sslip.io deploy/run.sh cloudflare
#
# Needs ../.env with the keys (CF_APP_ID, CF_APP_SECRET, LIVEKIT_*, OPENAI_API_KEY) and
# no phone settings. From the laptop, the robot then calls it:
#
#   uv run bench.py agent.py --transports cloudflare --remote https://$BENCH_HOST --runs 20
#
# Stop with: docker compose -f deploy/docker-compose.yml down
set -euo pipefail
cd "$(dirname "$0")"
: "${BENCH_HOST:?set BENCH_HOST, for example <ip with dashes>.sslip.io}"
TRANSPORT="${1:?livekit | cloudflare | cloudflare-webrtc}"
if grep -qE '^(CF_SIP_|DAILY_PHONE_|TWILIO_)' ../.env; then
  echo "remove phone settings from .env first" >&2; exit 1
fi
export BENCH_HOST TRANSPORT
docker compose down --remove-orphans >/dev/null 2>&1 || true
docker compose up -d --build
echo "agent on $TRANSPORT at https://$BENCH_HOST (logs: docker compose logs -f agent)"
