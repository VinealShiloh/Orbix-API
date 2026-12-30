# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Scheduler Service

Manages per-API refresh schedules. On each tick the service:
  1. Queries the source database for all rows
  2. Stores the result in Redis (snapshot cache)
  3. Records the run in scheduled_job_runs

The REST API proxy reads from the snapshot instead of hitting the source DB
on every request, protecting production databases from high read traffic.
"""

import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy import text

from app.core.engine import get_platform_engine, user_scoped_transaction

log = logging.getLogger(__name__)


# ── Interval limits ───────────────────────────────────────────────────────────
# Min: 5 minutes (300s) — prevents hammering source DB
# Max: 30 days  (2592000s)

MIN_INTERVAL_SECONDS = 300        # 5 minutes
MAX_INTERVAL_SECONDS = 2_592_000  # 30 days

# ── Snapshot row cap ─────────────────────────────────────────────────────────
# Prevents a scheduled job from pulling millions of rows into Redis/memory.
# Configurable via env var SCHEDULER_MAX_ROWS (default 50 000).
import os
MAX_SNAPSHOT_ROWS = int(os.environ.get("SCHEDULER_MAX_ROWS", 50_000))

# Kept for the /intervals hint endpoint (UI suggestions only — not enforced)
INTERVAL_OPTIONS: list[dict] = [
    {"label": "Every 5 minutes",  "seconds": 300},
    {"label": "Every 15 minutes", "seconds": 900},
    {"label": "Every 30 minutes", "seconds": 1800},
    {"label": "Every 1 hour",     "seconds": 3600},
    {"label": "Every 6 hours",    "seconds": 21600},
    {"label": "Every 12 hours",   "seconds": 43200},
    {"label": "Every 24 hours",   "seconds": 86400},
]


def _validate_interval(seconds: int) -> None:
    if seconds < MIN_INTERVAL_SECONDS:
        raise ValueError(f"Minimum refresh interval is 5 minutes ({MIN_INTERVAL_SECONDS}s).")
    if seconds > MAX_INTERVAL_SECONDS:
        raise ValueError(f"Maximum refresh interval is 30 days ({MAX_INTERVAL_SECONDS}s).")


def _make_label(seconds: int) -> str:
    """Generate a human-readable label for any interval in seconds."""
    if seconds < 3600:
        mins = seconds // 60
        return f"Every {mins} minute{'s' if mins != 1 else ''}"
    if seconds < 86400:
        hrs = seconds // 3600
        rem = (seconds % 3600) // 60
        base = f"Every {hrs} hour{'s' if hrs != 1 else ''}"
        return f"{base} {rem} min" if rem else base
    days = seconds // 86400
    rem = (seconds % 86400) // 3600
    base = f"Every {days} day{'s' if days != 1 else ''}"
    return f"{base} {rem}h" if rem else base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _serialize(obj: dict) -> dict:
    """Convert datetime values to ISO strings so the dict is JSON-safe."""
    out = {}
    for k, v in obj.items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def _next_run(interval_seconds: int, after: Optional[datetime] = None) -> datetime:
    base = after or _now()
    return base + timedelta(seconds=interval_seconds)


# ── CRUD ──────────────────────────────────────────────────────────────────────

def get_jobs_for_user(user_id: int) -> list[dict]:
    with user_scoped_transaction(user_id) as conn:
        rows = conn.execute(text("""
            SELECT sj.id, sj.name, sj.refresh_interval_seconds, sj.interval_label,
                   sj.is_active, sj.last_run_at, sj.next_run_at,
                   sj.created_at, sj.api_id,
                   ga.api_name, ga.base_path
            FROM scheduled_jobs sj
            JOIN generated_apis ga ON ga.id = sj.api_id
            WHERE sj.user_id = :uid
            ORDER BY sj.created_at DESC
        """), {"uid": user_id}).fetchall()
    return [_serialize(dict(r._mapping)) for r in rows]


def get_job(job_id: int, user_id: int) -> Optional[dict]:
    with user_scoped_transaction(user_id) as conn:
        row = conn.execute(text("""
            SELECT sj.*, ga.api_name, ga.base_path
            FROM scheduled_jobs sj
            JOIN generated_apis ga ON ga.id = sj.api_id
            WHERE sj.id = :jid AND sj.user_id = :uid
        """), {"jid": job_id, "uid": user_id}).fetchone()
    return _serialize(dict(row._mapping)) if row else None


def get_job_for_api(api_id: int, user_id: int) -> Optional[dict]:
    """Return the schedule for a specific API (at most one per API)."""
    with user_scoped_transaction(user_id) as conn:
        row = conn.execute(text("""
            SELECT sj.*, ga.api_name, ga.base_path,
                   (SELECT r.error_message FROM scheduled_job_runs r
                    WHERE r.job_id = sj.id ORDER BY r.started_at DESC LIMIT 1) AS last_error
            FROM scheduled_jobs sj
            JOIN generated_apis ga ON ga.id = sj.api_id
            WHERE sj.api_id = :aid AND sj.user_id = :uid
            ORDER BY sj.created_at DESC
            LIMIT 1
        """), {"aid": api_id, "uid": user_id}).fetchone()
    return _serialize(dict(row._mapping)) if row else None


def create_job(user_id: int, api_id: int, name: str,
               refresh_interval_seconds: int) -> dict:
    _validate_interval(refresh_interval_seconds)
    label = _make_label(refresh_interval_seconds)
    next_run = _next_run(refresh_interval_seconds)

    with user_scoped_transaction(user_id) as conn:
        row = conn.execute(text("""
            INSERT INTO scheduled_jobs
                (user_id, api_id, name, refresh_interval_seconds, interval_label, next_run_at)
            VALUES (:uid, :api_id, :name, :interval, :label, :next)
            RETURNING id
        """), {
            "uid": user_id, "api_id": api_id, "name": name,
            "interval": refresh_interval_seconds, "label": label,
            "next": next_run,
        }).fetchone()
    return get_job(row[0], user_id)


def update_job(job_id: int, user_id: int, **fields) -> Optional[dict]:
    allowed = {"name", "refresh_interval_seconds"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return get_job(job_id, user_id)

    if "refresh_interval_seconds" in updates:
        interval = updates["refresh_interval_seconds"]
        _validate_interval(interval)
        updates["interval_label"] = _make_label(interval)
        updates["next_run_at"] = _next_run(interval)

    set_clause = ", ".join(f"{k} = :{k}" for k in updates)
    updates["job_id"] = job_id
    updates["uid"] = user_id

    with user_scoped_transaction(user_id) as conn:
        conn.execute(text(
            f"UPDATE scheduled_jobs SET {set_clause}, updated_at = NOW() "
            f"WHERE id = :job_id AND user_id = :uid"
        ), updates)
    return get_job(job_id, user_id)


def toggle_job(job_id: int, user_id: int) -> Optional[dict]:
    with user_scoped_transaction(user_id) as conn:
        row = conn.execute(text(
            "SELECT is_active, refresh_interval_seconds, api_id FROM scheduled_jobs "
            "WHERE id = :jid AND user_id = :uid"
        ), {"jid": job_id, "uid": user_id}).fetchone()
        if not row:
            return None
        new_active = not row[0]
        next_run = _next_run(row[1]) if new_active else None
        conn.execute(text(
            "UPDATE scheduled_jobs SET is_active = :active, next_run_at = :next, "
            "updated_at = NOW() WHERE id = :jid AND user_id = :uid"
        ), {"active": new_active, "next": next_run, "jid": job_id, "uid": user_id})
        api_id = row[2]

    # Clear snapshot when paused so proxy falls back to live query
    if not new_active:
        from app.core.redis_client import delete_snapshot
        delete_snapshot(api_id)

    return get_job(job_id, user_id)


def delete_job(job_id: int, user_id: int) -> bool:
    job = get_job(job_id, user_id)
    if not job:
        return False

    with user_scoped_transaction(user_id) as conn:
        result = conn.execute(text(
            "DELETE FROM scheduled_jobs WHERE id = :jid AND user_id = :uid"
        ), {"jid": job_id, "uid": user_id})

    if result.rowcount > 0:
        from app.core.redis_client import delete_snapshot
        delete_snapshot(job["api_id"])
        return True
    return False


def get_run_history(job_id: int, user_id: int, limit: int = 20) -> list[dict]:
    with user_scoped_transaction(user_id) as conn:
        owns = conn.execute(text(
            "SELECT 1 FROM scheduled_jobs WHERE id = :jid AND user_id = :uid"
        ), {"jid": job_id, "uid": user_id}).fetchone()
        if not owns:
            return []
        rows = conn.execute(text("""
            SELECT id, started_at, completed_at, status,
                   rows_returned, duration_ms, error_message
            FROM scheduled_job_runs
            WHERE job_id = :jid
            ORDER BY started_at DESC
            LIMIT :lim
        """), {"jid": job_id, "lim": limit}).fetchall()
    return [_serialize(dict(r._mapping)) for r in rows]


# ── Execution ─────────────────────────────────────────────────────────────────

def get_due_jobs() -> list[dict]:
    """Return all active jobs whose next_run_at is now or past.

    Stays on the platform/bypass engine: the tick loop iterates across ALL
    users' jobs, so there's no single user_id to scope to. Setting
    app.user_id would either filter incorrectly or miss jobs entirely.
    """
    engine = get_platform_engine()
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT sj.id, sj.user_id, sj.api_id, sj.refresh_interval_seconds,
                   ga.schema_name, ga.table_name, c.db_type, ga.allowed_columns,
                   c.host, c.port, c.default_database, c.username, c.encrypted_password
            FROM scheduled_jobs sj
            JOIN generated_apis ga ON ga.id = sj.api_id
            JOIN user_database_connections c ON c.id = ga.connection_id
            WHERE sj.is_active = true AND sj.next_run_at <= NOW()
        """)).fetchall()
    return [_serialize(dict(r._mapping)) for r in rows]


def _fetch_rows(job: dict) -> list[dict]:
    """Query source DB and return all rows as a list of JSON-safe dicts."""
    from app.core.security import decrypt_string
    from app.drivers import get_sql_driver
    from app.core.engine import get_user_database_engine
    from app.routes.api_proxy import _row_to_dict

    password = decrypt_string(job["encrypted_password"])
    driver = get_sql_driver(job["db_type"] or "postgresql")
    engine = get_user_database_engine(
        job["host"], job["port"], job["default_database"],
        job["username"], password, db_type=job["db_type"] or "postgresql"
    )
    select_cols = driver.select_clause(job.get("allowed_columns"))
    fq_table = driver.qualified_table(job["schema_name"], job["table_name"])

    with engine.connect() as conn:
        # Cap rows to prevent OOM from very large tables being snapshotted into Redis.
        # Users needing more can raise SCHEDULER_MAX_ROWS env var.
        order = "ORDER BY (SELECT NULL) " if driver.needs_order_for_pagination() else ""
        page = {"limit": MAX_SNAPSHOT_ROWS + 1, "offset": 0}
        result = conn.execute(
            text(f"SELECT {select_cols} FROM {fq_table} {order}{driver.build_pagination(**page)}"), page
        )
        columns = list(result.keys())
        decoders = driver.decoders(result)
        rows = [_row_to_dict(row, columns, decoders) for row in result.fetchall()]

    # A partial snapshot would serve missing rows and a wrong total.
    if len(rows) > MAX_SNAPSHOT_ROWS:
        raise ValueError(f"Over {MAX_SNAPSHOT_ROWS:,} rows, too many to cache. Requests are read live.")
    return rows


def run_job(job: dict) -> None:
    """Execute a single scheduled job: fetch rows → store in Redis → record run."""
    from app.core.redis_client import set_snapshot

    engine = get_platform_engine()
    started = _now()
    run_id = None

    with engine.begin() as conn:
        row = conn.execute(text("""
            INSERT INTO scheduled_job_runs (job_id, started_at, status)
            VALUES (:jid, :ts, 'running') RETURNING id
        """), {"jid": job["id"], "ts": started}).fetchone()
        run_id = row[0]

    status = "failed"
    rows_returned = None
    error_message = None

    try:
        rows = _fetch_rows(job)
        rows_returned = len(rows)

        # TTL = interval * 1.5 so cache survives a slightly late scheduler tick
        ttl = int(job["refresh_interval_seconds"] * 1.5)
        set_snapshot(job["api_id"], rows, ttl)
        status = "success"

    except Exception as exc:
        error_message = str(exc)
        log.error(f"[Scheduler] Job {job['id']} (api_id={job['api_id']}) failed: {exc}")

    finally:
        completed = _now()
        duration_ms = int((completed - started).total_seconds() * 1000)
        next_run = _next_run(job["refresh_interval_seconds"], after=completed)

        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE scheduled_job_runs
                SET completed_at = :ts, status = :status,
                    rows_returned = :rows, duration_ms = :dur,
                    error_message = :err
                WHERE id = :rid
            """), {
                "ts": completed, "status": status, "rows": rows_returned,
                "dur": duration_ms, "err": error_message, "rid": run_id,
            })
            conn.execute(text("""
                UPDATE scheduled_jobs
                SET last_run_at = :last, next_run_at = :next, updated_at = NOW()
                WHERE id = :jid
            """), {"last": completed, "next": next_run, "jid": job["id"]})

    log.info(
        f"[Scheduler] Job {job['id']} api_id={job['api_id']} → "
        f"{status} | {rows_returned} rows | {duration_ms}ms"
    )
