# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - api_logs Partition Manager

Creates and maintains monthly range partitions for the api_logs table.
Called at application startup and by the nightly background loop in main.py.

Partition naming: api_logs_YYYY_MM  (e.g. api_logs_2026_04)
Each partition covers [first of month, first of next month).

The api_logs_default partition (created in schema.sql) catches any rows
that arrive before the named partition exists, so nothing is ever lost.
"""

import logging
from datetime import date
from sqlalchemy import text
from app.core.engine import get_platform_engine

log = logging.getLogger(__name__)


def _months_to_ensure(today: date, lookahead: int = 2) -> list[tuple[int, int]]:
    """Return (year, month) tuples for current month plus `lookahead` months ahead."""
    months = []
    year, month = today.year, today.month
    for _ in range(lookahead + 1):
        months.append((year, month))
        month += 1
        if month > 12:
            month = 1
            year += 1
    return months


def _partition_bounds(year: int, month: int) -> tuple[str, str]:
    """Return (start_inclusive, end_exclusive) as ISO date strings."""
    start = f"{year}-{month:02d}-01"
    if month == 12:
        end = f"{year + 1}-01-01"
    else:
        end = f"{year}-{month + 1:02d}-01"
    return start, end


def ensure_partitions(lookahead: int = 2) -> list[str]:
    """
    Create monthly api_logs partitions that do not yet exist.

    Args:
        lookahead: Number of future months to pre-create (default 2).

    Returns:
        List of partition names that were newly created.
    """
    today = date.today()
    engine = get_platform_engine()
    created = []

    with engine.begin() as conn:
        for year, month in _months_to_ensure(today, lookahead):
            partition_name = f"api_logs_{year}_{month:02d}"
            start, end = _partition_bounds(year, month)

            # Check if partition already exists
            exists = conn.execute(
                text("""
                    SELECT 1 FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname = :name
                """),
                {"name": partition_name}
            ).fetchone()

            if not exists:
                conn.execute(text(f"""
                    CREATE TABLE IF NOT EXISTS {partition_name}
                    PARTITION OF api_logs
                    FOR VALUES FROM ('{start}') TO ('{end}')
                """))
                created.append(partition_name)
                log.info(f"[Partitions] Created {partition_name} ({start} → {end})")

    return created


def drop_old_partitions(retain_months: int = 3) -> list[str]:
    """
    Detach and drop partitions older than `retain_months` months.
    Detach-before-drop is instantaneous (no table lock on parent).

    Args:
        retain_months: How many months of history to keep (default 3).

    Returns:
        List of partition names that were dropped.
    """
    today = date.today()
    engine = get_platform_engine()
    dropped = []

    # Calculate the oldest month we want to keep
    cutoff_month = today.month - retain_months
    cutoff_year = today.year
    while cutoff_month <= 0:
        cutoff_month += 12
        cutoff_year -= 1

    with engine.begin() as conn:
        # Find all api_logs_YYYY_MM partitions
        rows = conn.execute(text("""
            SELECT c.relname
            FROM pg_inherits i
            JOIN pg_class c ON c.oid = i.inhrelid
            JOIN pg_class p ON p.oid = i.inhparent
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE p.relname = 'api_logs'
              AND n.nspname = 'public'
              AND c.relname ~ '^api_logs_\\d{4}_\\d{2}$'
        """)).fetchall()

        for (relname,) in rows:
            # Parse YYYY_MM from the partition name
            try:
                parts = relname.split("_")
                p_year, p_month = int(parts[2]), int(parts[3])
            except (IndexError, ValueError):
                continue

            # Drop if older than retention window
            if (p_year, p_month) < (cutoff_year, cutoff_month):
                conn.execute(text(
                    f"ALTER TABLE api_logs DETACH PARTITION {relname} CONCURRENTLY"
                ))
                conn.execute(text(f"DROP TABLE IF EXISTS {relname}"))
                dropped.append(relname)
                log.info(f"[Partitions] Dropped old partition {relname}")

    return dropped
