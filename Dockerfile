FROM python:3.12-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PATH="/app/.venv/bin:${PATH}"
WORKDIR /app

FROM base AS dependencies
RUN python -m pip install --index-url https://pypi.org/simple \
    --only-binary=:all: --no-deps --no-cache-dir --disable-pip-version-check \
    --retries 5 --timeout 30 uv==0.13.15
COPY pyproject.toml uv.lock ./
ENV UV_LINK_MODE=copy
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-install-project --no-dev
RUN playwright install chromium

FROM base AS runtime
COPY --from=dependencies /app/.venv /app/.venv
RUN apt-get update \
    && apt-get install -y --no-install-recommends supervisor \
    && playwright install-deps chromium \
    && rm -rf /var/lib/apt/lists/*
COPY --from=dependencies /ms-playwright /ms-playwright
COPY src/ ./src/
COPY deploy/supervisord.conf /etc/supervisor/supervisord.conf
EXPOSE 8000
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/supervisord.conf"]
