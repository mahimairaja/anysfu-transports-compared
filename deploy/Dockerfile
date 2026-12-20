# The agent side of the benchmark, for a small Linux server. Keys come from the
# environment at run time (docker run --env-file), never baked into the image.
FROM python:3.13-slim

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /usr/local/bin/uv

WORKDIR /bench
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
# livekit-any-sfu comes from the commit pinned in pyproject.toml
COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --frozen --no-install-project
COPY . ./
RUN uv sync --no-dev --frozen \
    && uv run python -c "from livekit.plugins import silero; silero.VAD.load()"

ENV PYTHONUNBUFFERED=1
# TRANSPORT: livekit | cloudflare | cloudflare-webrtc
CMD ["sh", "-c", "uv run python deploy/agent_side.py agent.py ${TRANSPORT:-livekit}"]
