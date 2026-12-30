# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Redis Client (snapshot cache for scheduled queries)

Behavior
- Lazy connect on first use; cached client at module scope.
- If Redis is unreachable, returns None and lets callers fall through
  to the live DB query path. The cache is an optimization, never a
  dependency.
- **Retry on failure** (new): a previous version cached `None` after
  the first failed connect and never tried again — meaning if the app
  booted before Redis was ready, caching stayed disabled for the
  lifetime of the process. Now we re-attempt at most every
  RECONNECT_BACKOFF_SECONDS so the cache self-heals.

Key schema
  orbix:snapshot:{api_id}    JSON-string of row list
  orbix:snap_meta:{api_id}   JSON-string of {refreshed_at, row_count, ttl_seconds}

Status surface
- get_status() returns a small dict describing connection state +
  last error. Used by /monitoring/redis-status (admin-only) so the
  operator can validate Redis is reachable without exec-ing into the
  container.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Optional

log = logging.getLogger(__name__)

# ── State ────────────────────────────────────────────────────────────────────
_redis_client: Any = None
_last_attempt: float = 0.0
_last_error: Optional[str] = None
_connected_at: Optional[float] = None
_url_in_use: Optional[str] = None

# How long to wait between reconnect attempts when Redis is down. Keeps
# the cost low while Redis is unavailable, lets recovery happen quickly
# once Redis comes back.
RECONNECT_BACKOFF_SECONDS = 15


def _resolve_url() -> str:
    """
    Resolve the Redis URL. Pydantic Settings reads REDIS_URL via
    config.py, but we keep direct env access here to avoid an import
    cycle (config.py imports from places that eventually import this).
    """
    return (
        os.environ.get("REDIS_URL")
        or os.environ.get("REDIS_PRIVATE_URL")
        or "redis://localhost:6379/0"
    )


def get_redis():
    """
    Return the shared Redis client, or None when unavailable.

    Reconnect policy: if we don't have a client and the last attempt
    was more than RECONNECT_BACKOFF_SECONDS ago, try again. This
    means the app self-heals when Redis comes up AFTER boot.
    """
    global _redis_client, _last_attempt, _last_error, _connected_at, _url_in_use

    if _redis_client is not None:
        return _redis_client

    now = time.monotonic()
    if now - _last_attempt < RECONNECT_BACKOFF_SECONDS:
        return None

    _last_attempt = now
    try:
        import redis as redis_lib
        url = _resolve_url()
        client = redis_lib.from_url(url, decode_responses=True, socket_connect_timeout=3)
        client.ping()
    except Exception as e:
        _last_error = f"{type(e).__name__}: {e}"
        # Don't spam logs — info on retry, warning only on first failure
        if _connected_at is None:
            log.warning("[Redis] Unavailable on first connect — cache disabled: %s", _last_error)
        return None

    _redis_client = client
    _connected_at = now
    _last_error = None
    _url_in_use = url
    log.info("[Redis] Connected: %s", url.split("@")[-1])
    return _redis_client


def _drop_client(reason: str) -> None:
    """Forget the current client so the next call retries. Used after
    a Redis-level operation fails — the connection may have died."""
    global _redis_client, _last_error
    _redis_client = None
    _last_error = reason


# ── Snapshot helpers ──────────────────────────────────────────────────────────
def _snap_key(api_id: int) -> str:
    # "2": earlier snapshots could be silently cut short. They expire unread.
    return f"orbix:snapshot2:{api_id}"


def _meta_key(api_id: int) -> str:
    return f"orbix:snap_meta:{api_id}"


def get_snapshot(api_id: int) -> Optional[list]:
    """Cached row list for api_id, or None on miss / Redis down."""
    r = get_redis()
    if not r:
        return None
    try:
        raw = r.get(_snap_key(api_id))
        return json.loads(raw) if raw else None
    except Exception as e:
        log.warning("[Redis] get_snapshot(%s) error: %s", api_id, e)
        _drop_client(f"get_snapshot error: {e}")
        return None


def get_snapshot_meta(api_id: int) -> Optional[dict]:
    """Snapshot metadata dict (refreshed_at, row_count, ttl_seconds) or None."""
    r = get_redis()
    if not r:
        return None
    try:
        raw = r.get(_meta_key(api_id))
        return json.loads(raw) if raw else None
    except Exception:
        return None


def set_snapshot(api_id: int, rows: list, ttl_seconds: int) -> bool:
    """Store rows in Redis with the given TTL. Meta TTL lives slightly
    longer so 'refreshed_at' survives a late tick."""
    from datetime import datetime, timezone
    r = get_redis()
    if not r:
        return False
    try:
        payload = json.dumps(rows, default=str)
        meta = json.dumps({
            "refreshed_at": datetime.now(timezone.utc).isoformat(),
            "row_count": len(rows),
            "ttl_seconds": ttl_seconds,
        })
        pipe = r.pipeline()
        pipe.setex(_snap_key(api_id), ttl_seconds, payload)
        pipe.setex(_meta_key(api_id), ttl_seconds + 60, meta)
        pipe.execute()
        log.info("[Redis] Snapshot stored api_id=%s rows=%s ttl=%ss", api_id, len(rows), ttl_seconds)
        return True
    except Exception as e:
        log.warning("[Redis] set_snapshot(%s) error: %s", api_id, e)
        _drop_client(f"set_snapshot error: {e}")
        return False


def delete_snapshot(api_id: int) -> None:
    """Remove snapshot + meta for an API (e.g. when its job is deleted)."""
    r = get_redis()
    if not r:
        return
    try:
        r.delete(_snap_key(api_id), _meta_key(api_id))
    except Exception:
        pass


# ── Admin-facing introspection ────────────────────────────────────────────────
def get_status(force_probe: bool = True) -> dict:
    """
    Snapshot of cache connectivity. Returned by /monitoring/redis-status
    so the operator can confirm reachability without exec-ing into the
    container. Contains no secrets — the URL is redacted to host only.

    Setting force_probe=True (the default) actively triggers a connect
    attempt — bypassing the reconnect backoff — so the diagnostic
    endpoint always returns the current truth, not stale cached state.
    Without this, an endpoint hit before any API call would report
    'connected: false' just because nothing had exercised the cache yet.
    """
    global _last_attempt, _last_error

    # Active probe: try to connect right now. Reset the backoff timer so
    # the user gets an answer immediately. The cost is one extra Redis
    # round-trip per admin call — fine.
    if force_probe and _redis_client is None:
        _last_attempt = 0.0
        get_redis()  # populates _redis_client / _last_error as a side effect

    url = _url_in_use or _resolve_url()
    # Redact credentials from URL — only keep scheme://host:port
    try:
        from urllib.parse import urlparse
        p = urlparse(url)
        safe_host = f"{p.scheme}://{p.hostname or 'unknown'}:{p.port or 6379}"
    except Exception:
        safe_host = "unknown"

    # Live ping if we have a client — confirms the connection is still alive,
    # not just that we connected at some point in the past.
    live_ok = False
    live_error: Optional[str] = None
    if _redis_client is not None:
        try:
            live_ok = bool(_redis_client.ping())
        except Exception as e:
            live_error = f"{type(e).__name__}: {e}"
            _drop_client(f"ping failed: {e}")

    return {
        "configured":     _url_in_use is not None or os.environ.get("REDIS_URL") is not None,
        "connected":      _redis_client is not None and live_ok,
        "url":            safe_host,
        "connected_at":   _connected_at,
        "last_attempt":   _last_attempt or None,
        "last_error":     live_error or _last_error,
        "reconnect_in":   max(0, int(RECONNECT_BACKOFF_SECONDS - (time.monotonic() - _last_attempt))) if _redis_client is None else 0,
    }
