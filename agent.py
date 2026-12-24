"""The same voice agent on LiveKit, Cloudflare or Daily. Only the last lines differ.

    uv run agent.py livekit dev       # LiveKit Cloud (or your LiveKit server)
    uv run agent.py cloudflare        # Cloudflare Realtime SFU
    uv run agent.py daily             # a Daily room

Every call appends one line to results.jsonl: the transport, how long the call was, and the
delay after each of your turns until you heard the agent (LiveKit Agents' e2e_latency).
"""

import asyncio
import json
import os
import sys
import time

from dotenv import load_dotenv
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    JobProcess,
    cli,
    inference,
)
from livekit.plugins import openai, silero

load_dotenv()

TRANSPORT = (
    ""  # set when run as `uv run agent.py <transport>`; bench.py imports this file
)


class Assistant(Agent):
    def __init__(self) -> None:
        super().__init__(
            instructions=(
                "You are a friendly voice assistant. Keep every answer to one or two short "
                "sentences, with no lists or formatting, because your words are spoken aloud."
            ),
        )


def _append(line: str) -> None:
    with open("results.jsonl", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def measure(session: AgentSession) -> None:
    """Record each turn's delay, and write one result line when the call ends."""
    started = time.monotonic()
    delays: list[float] = []

    @session.on("conversation_item_added")
    def _on_item(ev) -> None:
        item = ev.item
        if getattr(item, "role", None) == "assistant":
            e2e = (item.metrics or {}).get("e2e_latency")
            if e2e is not None:
                delays.append(round(float(e2e), 3))

    @session.on("close")
    def _on_close(_ev) -> None:
        if not TRANSPORT:  # benchmarked by bench.py, which records its own results
            return
        row = {
            "transport": TRANSPORT,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "duration_s": round(time.monotonic() - started, 1),
            "e2e_latency_s": delays,
        }
        asyncio.get_event_loop().run_in_executor(None, _append, json.dumps(row))


def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()


# The same models on every transport, so only the transport differs. MODELS=inference
# (the default) uses LiveKit Inference with the LiveKit Cloud project's key; MODELS=openai
# uses the OpenAI plugins with OPENAI_API_KEY.
MODELS = os.environ.get("MODELS", "inference")
STT_MODEL = os.environ.get("STT_MODEL", "deepgram/nova-3")
LLM_MODEL = os.environ.get("LLM_MODEL", "openai/gpt-4.1-mini")
TTS_MODEL = os.environ.get("TTS_MODEL", "cartesia/sonic-3")


def models() -> dict:
    if MODELS == "openai":
        return {
            "stt": openai.STT(model="gpt-4o-mini-transcribe"),
            "llm": openai.LLM(model="gpt-4.1-mini"),
            "tts": openai.TTS(model="gpt-4o-mini-tts", voice="ash"),
        }
    return {
        "stt": inference.STT(STT_MODEL, language="en"),
        "llm": inference.LLM(LLM_MODEL),
        "tts": inference.TTS(TTS_MODEL),
    }


server = AgentServer()
server.setup_fnc = prewarm


@server.rtc_session(agent_name="compared")
async def entry(ctx: JobContext) -> None:
    session = AgentSession(
        **models(),
        vad=ctx.proc.userdata["vad"],
    )
    measure(session)
    await session.start(agent=Assistant(), room=ctx.room)
    await ctx.connect()
    await session.generate_reply(instructions="Greet the user and offer your help.")


if __name__ == "__main__":
    TRANSPORT = sys.argv.pop(1) if len(sys.argv) > 1 else ""
    if TRANSPORT not in ("livekit", "cloudflare", "cloudflare-webrtc", "daily"):
        sys.exit(
            "usage: uv run agent.py livekit|cloudflare|cloudflare-webrtc|daily [args]"
        )
    if TRANSPORT == "livekit":
        cli.run_app(server)
    elif TRANSPORT == "cloudflare":
        from shipvoice.anysfu.transports import cloudflare

        cloudflare.run_app(server)
    else:
        from shipvoice.anysfu.transports import daily

        daily.run_app(server)
