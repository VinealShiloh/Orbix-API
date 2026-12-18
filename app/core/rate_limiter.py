# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — PostgreSQL-backed rate limiter

Replaces in-process per-worker Python dicts.  All workers share the
same Postgres table so the limit is enforced globally.

Usage:
    allowed = pg_rate_limit("login", ip_address, limit=10, window=900)
    if not allowed:
        # return 429 / throttle response

Design:
    One row per attempt.  check_and_record() runs inside a transaction:
      1. DELETE expired rows for this key (slide the window)
      2. COUNT remaining rows
      3. INSERT a new row only when count < limit
    Returns True (allowed) or False (blocked).

    The slight race window between COUNT and INSERT (two workers both see
    count = limit-1 and both insert) is acceptable for a login throttle —
    the limit may be exceeded by at most (workers - 1) in a burst before
    the next cleanup settles it.  For brute-force protection this is fine.
    Use an advisory lock or SERIALIZABLE transaction if you need a hard cap.
"""

import logging

from sqlalchemy import text
from app.core.engine import get_platform_engine

log = logging.getLogger(__name__)


def pg_rate_limit(bucket: str, identifier: str, limit: int, window: int) -> bool:
    """
    Check rate limit and record the current attempt.

    Args:
        bucket:     Logical name, e.g. "login" or "forgot_password"
        identifier: Per-caller key, typically the client IP address
        limit:      Maximum allowed attempts within the window
        window:     Rolling window size in seconds

    Returns:
        True  — request is within the limit (attempt recorded)
        False — limit exceeded (attempt NOT recorded; caller should block)
    """
    key = f"{bucket}:{identifier}"
    engine = get_platform_engine()

    try:
        with engine.begin() as conn:
            # 1. Purge stale rows for this key (slide the window)
            conn.execute(
                text("""
                    DELETE FROM rate_limit_attempts
                    WHERE key = :key
                      AND attempted_at < NOW() - (:window * INTERVAL '1 second')
                """),
                {"key": key, "window": window},
            )

            # 2. Count remaining attempts in the window
            count = conn.execute(
                text("SELECT COUNT(*) FROM rate_limit_attempts WHERE key = :key"),
                {"key": key},
            ).scalar()

            if count >= limit:
                return False  # blocked — do NOT record this attempt

            # 3. Record the attempt
            conn.execute(
                text("INSERT INTO rate_limit_attempts (key, attempted_at) VALUES (:key, NOW())"),
                {"key": key},
            )

        return True

    except Exception as e:
        # Fail-open: if the table is missing or the DB is unreachable, allow
        # the request through so a missing migration never breaks login.
        # Log so the ops team knows to run migration 010.
        log.warning(f"[rate_limiter] falling back to allow (error: {e})")
        return True


def pg_count_recent_attempts(bucket: str, identifier: str, window: int) -> int:
    """
    Count attempts for (bucket, identifier) within the rolling window WITHOUT
    recording a new one.

    Used by lockout logic that should only count actual failures, not every
    call (unlike `pg_rate_limit`, which records on every invocation).

    Args:
        bucket:     Logical name, e.g. "login_failure"
        identifier: Per-target key, typically the email/username being targeted
        window:     Rolling window size in seconds

    Returns:
        int — number of attempts within the window. 0 on DB error (fail-open).
    """
    key = f"{bucket}:{identifier}"
    engine = get_platform_engine()

    try:
        with engine.begin() as conn:
            # Purge stale rows for this key so the count is window-accurate
            conn.execute(
                text("""
                    DELETE FROM rate_limit_attempts
                    WHERE key = :key
                      AND attempted_at < NOW() - (:window * INTERVAL '1 second')
                """),
                {"key": key, "window": window},
            )
            return conn.execute(
                text("SELECT COUNT(*) FROM rate_limit_attempts WHERE key = :key"),
                {"key": key},
            ).scalar() or 0
    except Exception as e:
        # Fail-open: missing table / DB blip must not lock everyone out
        log.warning(f"[rate_limiter] count fallback to 0 (error: {e})")
        return 0


def pg_record_attempt(bucket: str, identifier: str) -> None:
    """
    Record one attempt for (bucket, identifier) without checking any limit.

    Companion to `pg_count_recent_attempts`. Used when you want to log
    failures explicitly (e.g. after a wrong password) and check the count
    separately at the start of the next attempt.

    Fails silently on DB error so a missing migration / DB blip never
    breaks the calling flow.
    """
    key = f"{bucket}:{identifier}"
    engine = get_platform_engine()
    try:
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO rate_limit_attempts (key, attempted_at) VALUES (:key, NOW())"),
                {"key": key},
            )
    except Exception as e:
        log.warning(f"[rate_limiter] record failed (error: {e})")


def pg_clear_attempts(bucket: str, identifier: str) -> None:
    """
    Delete all attempts for (bucket, identifier). Used after a successful
    login so the failure counter resets and the user isn't accidentally
    locked out by a partner / different device using the right password.
    """
    key = f"{bucket}:{identifier}"
    engine = get_platform_engine()
    try:
        with engine.begin() as conn:
            conn.execute(
                text("DELETE FROM rate_limit_attempts WHERE key = :key"),
                {"key": key},
            )
    except Exception as e:
        log.warning(f"[rate_limiter] clear failed (error: {e})")


def check_api_key_rate_limit(api_key_id: int, limit_per_minute: int) -> tuple[bool, str]:
    """
    DB-backed per-minute rate limit for an API key (accurate across multiple workers).
    Returns (True, "") if under limit, or (False, reason) if exceeded.

    The limit comes from the key's own rate_limit_per_minute column — it is
    abuse protection, not a plan limit.

    Stays on the platform/bypass engine intentionally: it doesn't have user_id
    in scope (called from the api_proxy rate-limit middleware with only an
    api_key_id). Routing this through RLS without app.user_id would silently
    return zero rows — i.e., "no requests yet, allow everything" — which is a
    security bug. api_key_id is globally unique so cross-tenant counting isn't
    a concern.
    """
    if limit_per_minute <= 0:
        return True, ""
    engine = get_platform_engine()
    with engine.connect() as conn:
        count = conn.execute(
            text(
                "SELECT COUNT(*) FROM api_logs "
                "WHERE api_key_id = :kid AND timestamp > NOW() - INTERVAL '60 seconds'"
            ),
            {"kid": api_key_id}
        ).scalar() or 0
    if count >= limit_per_minute:
        return False, f"Rate limit exceeded: {count}/{limit_per_minute} requests in the last 60 seconds"
    return True, ""
