# syntax=docker/dockerfile:1
# Jarvis server only (channels, app API + dashboard, routines, headless features). What does and doesn't
# work in a container, and how the Claude login persists: docs/platforms.md.
#
#   docker compose up -d --build            # see docker-compose.yml
#   docker build -t jarvis .                # plain build
#   docker build --build-arg EXTRAS="" .    # without local speech-to-text (smaller image)
ARG UV_VERSION=0.13.12
FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

FROM python:3.12-slim-bookworm

# uv extras to install (space separated). voice = faster-whisper speech-to-text for voice memos.
ARG EXTRAS="voice"
# Node.js is only needed for sub-agents whose MCP servers start with npx/node.
ARG INSTALL_NODE=false
ARG UID=1000

COPY --from=uv /uv /uvx /usr/local/bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg fonts-dejavu-core git tini \
    && if [ "$INSTALL_NODE" = "true" ]; then apt-get install -y --no-install-recommends nodejs npm; fi \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid "$UID" --shell /bin/bash jarvis \
    && mkdir -p /app /data \
    && chown jarvis:jarvis /app /data

USER jarvis
WORKDIR /app
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:/home/jarvis/.local/bin:$PATH" \
    JARVIS_ROOT=/data \
    JARVIS_CONTAINER=1 \
    JARVIS_BIND_HOST=0.0.0.0

# Dependencies first (cached until pyproject.toml / uv.lock change), then the project itself.
COPY --chown=jarvis:jarvis pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/home/jarvis/.cache/uv,uid=${UID},gid=${UID} \
    uv sync --frozen --no-dev --no-install-project $(for e in $EXTRAS; do printf -- '--extra %s ' "$e"; done)

COPY --chown=jarvis:jarvis README.md LICENSE config.example.yaml agents.example.yaml .env.example ./
COPY --chown=jarvis:jarvis workspace.example ./workspace.example
COPY --chown=jarvis:jarvis src ./src
COPY --chown=jarvis:jarvis docker/entrypoint.sh /usr/local/bin/jarvis-entrypoint
RUN --mount=type=cache,target=/home/jarvis/.cache/uv,uid=${UID},gid=${UID} \
    uv sync --frozen --no-dev $(for e in $EXTRAS; do printf -- '--extra %s ' "$e"; done) \
    # the Claude Code CLI ships inside claude-agent-sdk; `claude` = that binary (via jarvis-claude)
    && ln -s /app/.venv/bin/jarvis-claude /app/.venv/bin/claude \
    && mkdir -p /home/jarvis/.claude /home/jarvis/.cache /home/jarvis/.local/state

# /data = JARVIS_ROOT (instances/<name>/{config.yaml,.env,workspace,data}); /home/jarvis = Claude login
# (~/.claude, ~/.claude.json), model caches and logs.
VOLUME ["/data", "/home/jarvis"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:'+os.environ.get('JARVIS_PORT','8787')+'/healthz',timeout=4).status==200 else 1)"

ENTRYPOINT ["tini", "--", "jarvis-entrypoint"]
CMD ["run"]
