# =============================================================
# OrbixAPI — Production Docker Image
#
# Build:   docker build -t orbixapi .
# Run:     docker-compose up          (recommended)
#      or: docker run -p 8000:8000 --env-file .env orbixapi
# =============================================================

FROM python:3.13-slim

# Prevent Python from writing .pyc files and buffering stdout/stderr
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# ── Layer 1: dependencies (pinned via lockfile for supply chain safety) ──
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

# ── Layer 2: application code ────────────────────────────────────────
COPY app/ ./app/
COPY schema.sql .
COPY migrations/ ./migrations/
# scripts/ — operational helpers (seed-staging.py, backup.sh, etc).
# Included in the image so they can be run from a deployed container's
# shell. Tiny — adds <10KB to the image.
COPY scripts/ ./scripts/

# ── Security: run as non-root user ───────────────────────────────────
# `secrets` is created here so the named volume mounted over it inherits
# appuser ownership. Docker seeds an empty named volume from the image path,
# ownership included; a directory that does not exist in the image is created
# root-owned and the container cannot write it.
RUN mkdir -p /app/logs /app/secrets \
    && adduser --disabled-password --gecos '' appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# ── Docker healthcheck (used by docker-compose + orchestrators) ──────
# Uses ${PORT:-8000} so the check matches whatever port the app is actually on.
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD sh -c 'python -c "import os,urllib.request; urllib.request.urlopen(f\"http://localhost:{os.environ.get(\"PORT\",\"8000\")}/health\")"'

# ── Start the ASGI server ───────────────────────────────────────────
# --workers 2 is a safe default for 1–2 CPU VPS.
# --port ${PORT:-8000}: respects the $PORT injected by Heroku/Fly/Render, falls
#   back to 8000 for local docker-compose. SHELL form (no JSON array) is
#   required so the shell can expand ${PORT}.
# --proxy-headers: trust X-Forwarded-For/Proto from the load balancer in front so
#   request.client.host reflects the real user IP (critical for rate limiting).
# --forwarded-allow-ips=*: accept forwarded headers from all upstream proxies —
#   safe ONLY behind a proxy that strips client-supplied XFF before the container sees it.
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 2 --proxy-headers --forwarded-allow-ips=*
