# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Rate Limit Response Headers
Tracks per-API-key request counts in a 60-second sliding window and injects
standard X-RateLimit-* headers on every successful API proxy response.

Design decisions:
  - In-process dict (thread-safe via lock) — accurate for single-worker deploys.
  - If Redis is configured in future, swap the counter backend here.
  - Only applied when an API key is present (key_id is not None).
  - Headers match GitHub/Stripe convention: Limit, Remaining, Reset.
"""

import time
import threading

WINDOW_SECONDS = 60

_counts: dict[str, tuple[int, float]] = {}   # key_id → (count, window_start)
_lock = threading.Lock()


def _get_window_start(now: float) -> float:
    """Round down to the nearest window boundary."""
    return now - (now % WINDOW_SECONDS)


def track_and_get_headers(key_id: str | int | None, limit: int) -> dict[str, str]:
    """
    Increment the request counter for *key_id* in the current window and return
    the X-RateLimit-* headers dict.  Returns an empty dict when key_id is None.
    """
    if key_id is None:
        return {}

    str_key = str(key_id)
    now = time.time()
    window_start = _get_window_start(now)

    with _lock:
        count, ws = _counts.get(str_key, (0, window_start))
        if ws < window_start:
            # New window — reset counter
            count, ws = 0, window_start
        count += 1
        _counts[str_key] = (count, ws)

    remaining = max(0, limit - count)
    reset_at = int(ws + WINDOW_SECONDS)

    return {
        "X-RateLimit-Limit":     str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset":     str(reset_at),
    }


def apply_rate_limit_headers(request, response) -> None:
    """
    Read rl_key_id / rl_limit from request.state (set by _check_auth in api_proxy)
    and inject X-RateLimit-* headers into *response* in-place.
    """
    key_id = getattr(request.state, "rl_key_id", None)
    limit  = getattr(request.state, "rl_limit",  100)
    headers = track_and_get_headers(key_id, limit)
    for k, v in headers.items():
        response.headers[k] = v
