# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Migration runner. Runs on app startup before uvicorn accepts traffic.

Reads `migrations/*.sql`, applies any that haven't been recorded in the
`schema_migrations` table, in numeric-prefix order, each inside its own
transaction. Records the version + timestamp on success.

Failure mode is loud: any migration error → the process exits non-zero
and the app doesn't boot. This is intentional. The alternative — boot
with a partially-applied schema — is how the 2026-07-03 is_demo incident
happened (prod DB was missing migration 016 for weeks and nobody noticed
until every route started 500'ing).

Brownfield handling: on first run against a DB that predates this
runner, `schema_migrations` doesn't exist yet. We CREATE it and then
apply every migration on disk. We do NOT try to guess how far such a
DB already is — that guess is what caused the 2026-07-03 incident:
the runner saw a `users` table, recorded all 16 migrations as applied
without running them, and logged "schema is up to date" against a DB
that was missing `is_demo`. Every migration is written to be safe to
re-run (IF NOT EXISTS / CREATE OR REPLACE / DROP IF EXISTS, and 001
skips itself when api_logs is already partitioned), so re-applying
them against a DB already at HEAD is a no-op.

Uses the bypass-role DB URL from settings — migrations do DDL, so
they need owner privileges, not the RLS-enforced app role.
"""
from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

log = logging.getLogger("orbix.migrations")


# Match `NNN_something.sql` — three-digit numeric prefix required.
MIGRATION_FILE_RE = re.compile(r"^(\d{3})_.+\.sql$")


def _discover(migrations_dir: Path) -> list[tuple[int, Path]]:
    """Return sorted [(version, path), ...] for every well-named .sql file."""
    out: list[tuple[int, Path]] = []
    for p in sorted(migrations_dir.iterdir()):
        m = MIGRATION_FILE_RE.match(p.name)
        if not m:
            continue
        out.append((int(m.group(1)), p))
    out.sort(key=lambda t: t[0])
    return out


def _bootstrap_state(conn) -> None:
    """
    Create schema_migrations if missing. Returns nothing but the caller
    can query is_empty afterwards.
    """
    from sqlalchemy import text
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    INTEGER     PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            filename   TEXT        NOT NULL
        )
    """))


def _applied_versions(conn) -> set[int]:
    from sqlalchemy import text
    rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
    return {r[0] for r in rows}


def _has_statements(sql: str) -> bool:
    """False for a file that is only comments/whitespace (a reserved slot)."""
    body = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    return bool(body.strip())


def _apply_one(engine, version: int, path: Path) -> None:
    """Apply a single migration file inside its own transaction."""
    from sqlalchemy import text
    sql = path.read_text(encoding="utf-8")
    with engine.begin() as conn:  # begin() = auto-commit-or-rollback
        # Raw DBAPI cursor, no parameters: exec_driver_sql() hands psycopg2 an
        # empty parameter mapping, which makes it treat a literal % in the SQL
        # as a placeholder (001 uses format('%I') inside plpgsql) and fail with
        # "immutabledict is not a sequence".
        if _has_statements(sql):
            cursor = conn.connection.cursor()
            try:
                cursor.execute(sql)
            finally:
                cursor.close()
        else:
            # Comment-only file (005 is a reserved-but-unused slot). psycopg2
            # rejects an empty query, so record it without executing.
            log.info("    (no statements — recording as applied)")
        conn.execute(
            text("""
                INSERT INTO schema_migrations (version, filename)
                VALUES (:v, :f)
                ON CONFLICT (version) DO NOTHING
            """),
            {"v": version, "f": path.name},
        )


def run(migrations_dir: Path | None = None) -> None:
    """
    Public entry point. Called from app.main startup. Also runnable as
    a script: `python -m scripts.apply_migrations`.

    Raises SystemExit on any error so the app doesn't half-boot on a
    partially-applied schema.
    """
    from sqlalchemy import create_engine
    from app.core.config import settings

    root = migrations_dir or Path(__file__).resolve().parent.parent / "migrations"
    if not root.is_dir():
        log.warning("migrations dir %s not found — skipping", root)
        return

    all_migrations = _discover(root)
    if not all_migrations:
        log.info("no migration files discovered in %s", root)
        return

    engine = create_engine(settings.database_url, isolation_level="AUTOCOMMIT")

    lock = None
    try:
        # The app boots two workers and each one calls this. IF NOT EXISTS does
        # not make concurrent CREATE TABLE safe, and the worker that loses takes
        # the whole app down with it. The second one waits here instead, then
        # finds nothing to do. invalidate() below closes the session, which is
        # what releases the lock.
        lock = engine.connect()
        lock.exec_driver_sql("SELECT pg_advisory_lock(727249)")
        with engine.begin() as conn:
            _bootstrap_state(conn)
            applied = _applied_versions(conn)

        # Anything not in `applied` needs to run. Each in its own txn.
        pending = [(v, p) for v, p in all_migrations if v not in applied]
        if not pending:
            log.info("schema is up to date (%d migrations applied)", len(applied))
            return

        log.info("applying %d pending migration(s): %s",
                 len(pending), [f"{v:03d}" for v, _ in pending])
        for version, path in pending:
            log.info("  → %s", path.name)
            _apply_one(engine, version, path)
        log.info("done — %d migration(s) applied", len(pending))

    except Exception as e:
        # Loud failure. App won't boot with a partial schema.
        log.error("migration failed, refusing to boot app: %s", e, exc_info=True)
        raise SystemExit(f"MIGRATION FAILURE: {e}") from e
    finally:
        if lock is not None:
            lock.invalidate()
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    run()
    sys.exit(0)
