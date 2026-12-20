# December 20, 2026: one server in ca-central-1

- Agent: `agent.py` on an AWS c7i.large (2 vCPU), Ubuntu 24.04, run natively behind Caddy
- Models: LiveKit Inference with `deepgram/nova-3`, `openai/gpt-4.1-mini` and `cartesia/sonic-3`
- Caller: `bench.py --remote` from a laptop in Toronto, 20 calls per transport plus one warm-up each
- Transports: `livekit` (LiveKit Cloud), `cloudflare` (WebSocket adapters), `cloudflare-webrtc` (the agent as a WebRTC peer)

| transport | heard p50 | heard p95 | answered | lost packets | late frames | CPU s per call min | peak MB |
| --- | --- | --- | --- | --- | --- | --- | --- |
| livekit | 0.80 s | 1.36 s | 100/100 | not reported | not reported | 11.7 | 2,920 |
| cloudflare | 1.44 s | 1.96 s | 100/100 | 0 | 0 | 6.8 | 970 |
| cloudflare-webrtc | 1.22 s | 1.77 s | 100/100 | 0 | 3 | 9.3 | 1,010 |

Setup times are in `calls.csv`, but they don't compare across transports: Cloudflare's
start when the robot clicks Start, before the browser publishes; LiveKit's start after the
robot has joined the room.

The Cloudflare robot listens through Chrome and the LiveKit robot through the LiveKit Python
SDK, so the two Cloudflare rows compare fairly with each other, and LiveKit's row only
roughly.

Files:

- `calls.csv`: one row per call, joined with the server's CPU and memory by `deploy/join_metrics.py`
- `server-metrics-*.csv`: the agent process tree's CPU seconds and memory every 0.5 s, from `deploy/agent_side.py`
- `laptop-sanity-calls.csv`: 3 calls each with the agent on the laptop, to check the harness
