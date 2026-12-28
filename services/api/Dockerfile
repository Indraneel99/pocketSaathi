# Production API image. Build from the repo root:
#   docker build -f services/api/Dockerfile -t pocketsaathi-api .
FROM python:3.12-slim-bookworm

# Playwright's bundled Node driver needs libatomic, which the slim image omits.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.7.20 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1

# Keep the repo layout so app.config.REPO_ROOT (parents[3]) resolves to /opt/pocketsaathi.
WORKDIR /opt/pocketsaathi/services/api

COPY services/api/pyproject.toml services/api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY services/api/ ./
RUN uv sync --frozen --no-dev

COPY services/api/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh \
    && mkdir -p /data/media

ENV PATH="/opt/pocketsaathi/services/api/.venv/bin:$PATH" \
    MEDIA_DIR=/data/media

EXPOSE 8000
ENTRYPOINT ["docker-entrypoint.sh"]
