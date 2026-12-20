# The agent side of the benchmark, for a small Linux server. Keys come from the
# environment at run time (docker run --env-file), never baked into the image.
FROM python:3.13-slim

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /usr/local/bin/uv

WORKDIR /bench
# livekit-any-sfu from the spike branch, next to this repo (see run.sh)
COPY livekit-any-sfu /livekit-any-sfu
COPY anysfu-transports-compared/pyproject.toml anysfu-transports-compared/uv.lock ./
RUN sed -i 's#path = "../livekit-any-sfu"#path = "/livekit-any-sfu"#' pyproject.toml \
    && uv sync --no-dev --frozen --no-install-project 2>/dev/null || uv sync --no-dev
COPY anysfu-transports-compared/ ./
RUN sed -i 's#path = "../livekit-any-sfu"#path = "/livekit-any-sfu"#' pyproject.toml \
    && uv sync --no-dev \
    && uv run python -c "from livekit.plugins import silero; silero.VAD.load()"

ENV PYTHONUNBUFFERED=1
# TRANSPORT: livekit | cloudflare | cloudflare-webrtc
CMD ["sh", "-c", "uv run python deploy/agent_side.py agent.py ${TRANSPORT:-livekit}"]
