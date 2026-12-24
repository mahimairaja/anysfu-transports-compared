# One voice agent, three media servers

The same [LiveKit Agents](https://github.com/livekit/agents) voice agent on LiveKit,
Cloudflare Realtime SFU and Daily. I talk to it on each one and compare two numbers: how long
I wait after I stop talking until I hear the agent, and what the media costs per call.

The agent code is identical on all three. Only the last lines of [`agent.py`](agent.py) pick
the transport, through [ShipVoice](https://github.com/shipvoicekit/shipvoice).
Built from the
[three transports idea](https://docs.shipvoice.dev/ideas#three-transports).

## Results

20 robot calls per transport (100 lines each) on December 20, 2026, from one AWS c7i.large
(2 vCPU) in ca-central-1, with LiveKit Inference models (`deepgram/nova-3`,
`openai/gpt-4.1-mini`, `cartesia/sonic-3`) and the caller on a laptop in Toronto.
These calls ran on livekit-any-sfu at commit `9c699e6`, before it became part of ShipVoice.

| Transport | Heard p50 | Heard p95 | Answered | Lost packets | Late frames | CPU s per call min | Peak MB |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LiveKit Cloud | 0.80 s | 1.36 s | 100/100 | not reported | not reported | 11.7 | 2,920 |
| Cloudflare, WebSocket adapters | 1.44 s | 1.96 s | 100/100 | 0 | 0 | 6.8 | 970 |
| Cloudflare, WebRTC | 1.22 s | 1.77 s | 100/100 | 0 | 3 | 9.3 | 1,010 |

"Heard" runs from the end of the robot's line to the first agent audio it hears. The
Cloudflare robot listens through Chrome and the LiveKit one through the LiveKit Python SDK, so
the two Cloudflare rows compare fairly with each other and LiveKit's only roughly. Every call,
the server's CPU and memory, and the method are in
[`results/2026-12-20-aws-ca-central-1`](results/2026-12-20-aws-ca-central-1/).

## Run it

```sh
cp .env.example .env              # fill in the keys for the transports you want to try
uv run agent.py livekit dev       # then talk to it in the LiveKit Agents Playground
uv run agent.py cloudflare        # opens a test page link
uv run agent.py daily             # prints a Daily room link
uv run compare.py                 # the table, from results.jsonl
```

Each call adds one line to `results.jsonl`. Set the media prices in `compare.py` from each
provider's pricing page; the model cost (STT, LLM, TTS) is the same everywhere, so it's left
out.

## Benchmark your own agent

`bench.py` runs any LiveKit agent file on each transport and calls it with a robot instead of
a person, so every run says the same five lines:

```sh
uv run bench.py agent.py                                   # this repo's agent
uv run bench.py path/to/your_agent.py --transports livekit,daily --runs 20
```

Your file needs one module-level `AgentServer`, as in LiveKit's starter. It is imported, not
run, so its last line doesn't matter. For each transport the bench starts your agent on it,
makes one warm-up call that isn't counted, then `--runs` calls, and prints:

| Column | Meaning |
| --- | --- |
| setup ms | from the robot joining to the agent's greeting (p50) |
| heard p50, p95 | from the end of each robot line to the first agent audio the robot hears |
| answered | lines the agent answered, out of lines said |

The robot joins the way a user would: a LiveKit room with the LiveKit SDK, the Daily room
with daily-python, and Cloudflare's test page in headless Chrome (so the browser's WebRTC is
in the number). The heard delay includes the network both ways, unlike `e2e_latency`, which
is measured inside the agent. The robot's lines are made once with OpenAI TTS and cached in
`.bench/`; your agent's logs go to `.bench/agent-<transport>.log`.

Run everything on the same machine and network, and compare p95 as well as p50: the
transports differ most in the tail.

## How it's measured

In the simple mode above (`agent.py` plus `compare.py`):

- The delay is LiveKit Agents' own `e2e_latency` for each agent turn: from when I stop
  talking to the agent's first audio. It means the same thing on all three.
- Same models (OpenAI STT, LLM and TTS), same machine, same network, same questions.
- p50 and p95 over every turn on that transport.

## What I learnt

- The transport changes the wait less than the models do, but it shows: on Cloudflare,
  WebRTC answered about 0.2 s sooner than the WebSocket adapters (1.22 s against 1.44 s at
  the median).
- The WebSocket adapters used the least agent CPU (6.8 s per call minute, against 9.3 for
  WebRTC and 11.7 for LiveKit's agent server). That is aiortc's cost on one side, and
  LiveKit's ready job processes on the other.
- Nothing was lost: every line was answered on every transport, with no lost packets.
- Measure where the user listens. The robot hears through a real client, so its numbers
  include the network and the client's jitter buffer, which `e2e_latency` inside the agent
  does not.

## License

Apache-2.0
