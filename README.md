# One voice agent, three media servers

The same [LiveKit Agents](https://github.com/livekit/agents) voice agent on LiveKit,
Cloudflare Realtime SFU and Daily. I talk to it on each one and compare two numbers: how long
I wait after I stop talking until I hear the agent, and what the media costs per call.

The agent code is identical on all three. Only the last lines of [`agent.py`](agent.py) pick
the transport, through [livekit-any-sfu](https://github.com/shipvoicekit/livekit-any-sfu).
Built from the
[three transports idea](https://anysfu.shipvoice.dev/ideas/three-transports/).

## Results

_Coming soon: a table from `compare.py` after the same five-minute script on each transport._

Recording: _coming soon_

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

## How it's measured

- The delay is LiveKit Agents' own `e2e_latency` for each agent turn: from when I stop
  talking to the agent's first audio. It means the same thing on all three.
- Same models (OpenAI STT, LLM and TTS), same machine, same network, same questions.
- p50 and p95 over every turn on that transport.

## What I learnt

_To fill in after the runs._

## License

Apache-2.0
