# syntax=docker/dockerfile:1
FROM python:3.12-slim AS api-build

COPY --from=ghcr.io/astral-sh/uv:0.11.3 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev
COPY backend/alembic.ini ./
COPY backend/app ./app
COPY vendor/finance-skills ./vendor/finance-skills

FROM api-build AS worker-build
RUN uv sync --frozen --no-dev --group worker

FROM python:3.12-slim AS api
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 HOME=/tmp XDG_CACHE_HOME=/tmp/.cache
WORKDIR /app
RUN addgroup --system --gid 10001 appgroup \
  && adduser --system --uid 10001 --gid 10001 --home /tmp --no-create-home appuser
COPY --from=api-build --chown=10001:10001 /app /app
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health/live')"
CMD ["uvicorn", "app.app:app", "--host", "0.0.0.0", "--port", "8000"]

FROM python:3.12-slim AS worker
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 HOME=/tmp XDG_CACHE_HOME=/tmp/.cache
WORKDIR /app
RUN addgroup --system --gid 10001 appgroup \
  && adduser --system --uid 10001 --gid 10001 --home /tmp --no-create-home appuser
COPY --from=worker-build --chown=10001:10001 /app /app
USER appuser
HEALTHCHECK --interval=15s --timeout=5s --retries=5 \
  CMD python -c "import os, redis; redis.Redis.from_url(os.environ.get('REDIS_URL', 'redis://redis:6379/0')).ping()"
CMD ["sh", "-c", "exec rq worker --with-scheduler --url \"${REDIS_URL:-redis://redis:6379/0}\" company-intelligence"]
