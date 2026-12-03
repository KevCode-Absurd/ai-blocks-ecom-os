# AI Blocks D2C OS on your own server. Build and run it from the pack folder with Docker Compose:
#   docker compose -f deploy/server/docker-compose.yml up -d --build
# The full steps (signing Claude in, the console password, backups) are in deploy/server/README.md.
#
# No key is baked into the image. Brand keys stay in clients/<brand>/.env on the server's disk (a mounted folder), and
# the AI runs on the owner's Claude plan through the Claude Code CLI. Never put an Anthropic API key here.
FROM python:3.11-slim

ARG AIB_UID=1000
ENV PYTHONIOENCODING=utf-8 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/var/lib/aib \
    CLAUDE_CONFIG_DIR=/var/lib/aib/claude \
    DISABLE_AUTOUPDATER=1

# Node.js and the Claude Code CLI: writing, questions and reviews run `claude -p` on the owner's Claude plan.
# tini passes Ctrl+C and stop signals to the app; git and curl are used by some data pulls and by Claude Code.
RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs npm git curl ca-certificates tini \
    && npm install -g @anthropic-ai/claude-code \
    && npm cache clean --force \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# The app runs as its own user, never as root. Its home holds the Claude sign-in (a volume, see docker-compose.yml).
RUN useradd --uid "${AIB_UID}" --home-dir /var/lib/aib --create-home --shell /bin/bash aib

WORKDIR /app
COPY . /app
# Installed in place (-e): the app finds clients/, agency/, agents/ and knowledge/ next to its own code in /app.
RUN pip install -e ".[agent]" \
    && mkdir -p /app/clients /app/agency /var/lib/aib/claude \
    && chown -R aib:aib /app /var/lib/aib

USER aib
EXPOSE 8767
ENTRYPOINT ["/usr/bin/tini", "--"]
# Inside the container the console must listen on the container's own network, or Docker cannot pass traffic in.
# docker-compose.yml publishes it on the server's 127.0.0.1 only, so the outside world reaches it only through Caddy
# or a tunnel. Every visitor then signs in with the brand's console password or a personal link.
CMD ["python", "-m", "core.console", "--host", "0.0.0.0", "--port", "8767"]
