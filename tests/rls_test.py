#!/usr/bin/env python3
# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
RLS regression test — run in CI against a fresh Postgres service container.

What this proves:
  1. orbix_app role exists with the correct attributes (LOGIN, no BYPASSRLS)
  2. Connecting as orbix_app WITHOUT setting app.user_id returns 0 rows
     from every RLS-protected table (the "fail-closed" property)
  3. With SET LOCAL app.user_id = '<id>', only that user's rows are visible
  4. Cross-tenant SELECT (user A trying to read user B's row by id) returns 0 rows
  5. INSERT with a wrong user_id is rejected by Postgres (not silently allowed)
  6. Tables intentionally NOT under RLS (users, rate_limit_attempts) still work

Run locally:
    psql "$DB_URL" -f schema.sql
    psql "$DB_URL" -f migrations/014_add_column_aliases.sql
    psql "$DB_URL" -f migrations/015_add_rls_policies.sql
    DATABASE_URL="$DB_URL" python tests/rls_test.py

In CI: invoked from .github/workflows/ci.yml under the `rls` job after
the Postgres service container is up and migrations have been applied.

Exits 0 on success, non-zero with a clear message on failure.
"""
from __future__ import annotations

import os
import sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


ADMIN_URL = os.environ.get("DATABASE_URL")
if not ADMIN_URL:
    print("❌ DATABASE_URL not set", file=sys.stderr)
    sys.exit(2)

# Test password we'll set on orbix_app for the duration of this test.
# Will be cleared at the end. Never read from env — generated per-run.
import secrets
TEST_PWD = secrets.token_urlsafe(24)


def fail(msg: str) -> None:
    print(f"❌ {msg}", file=sys.stderr)
    sys.exit(1)


def ok(msg: str) -> None:
    print(f"✓  {msg}")


def main() -> None:
    print("RLS regression test\n" + "=" * 40)

    # DATABASE_URL is a bare postgresql:// because psql reads it too. SQLAlchemy
    # 2.1 resolves that to psycopg 3, which is not installed, so name the driver.
    admin = create_engine(
        make_url(ADMIN_URL).set(drivername="postgresql+psycopg2"), future=True
    )

    # 0. Set a known password on orbix_app for the test, and prepare test data.
    with admin.begin() as conn:
        conn.execute(text(f"ALTER ROLE orbix_app WITH LOGIN PASSWORD '{TEST_PWD}'"))

    # Create two test users + connections + APIs. Use raw SQL since we don't
    # want to import any app code (keeps the test isolated from app changes).
    with admin.begin() as conn:
        # users — assumes the table has id, username, email, password_hash, is_active
        # Use minimal NOT NULL columns; check schema if this errors.
        conn.execute(text("DELETE FROM generated_apis WHERE base_path LIKE '/api/rls_test/%'"))
        conn.execute(text("DELETE FROM user_database_connections WHERE connection_name LIKE 'rls_test_%'"))
        conn.execute(text("DELETE FROM users WHERE username LIKE 'rls_test_%'"))

        ua = conn.execute(text("""
            INSERT INTO users (username, email, password_hash, is_active)
            VALUES ('rls_test_a', 'a@rls.test', 'fake_hash', true)
            RETURNING id
        """)).scalar()
        # B is soft-deleted because one_account_only (migration 020) allows a
        # single live row. RLS keys on user_id alone, so isolation is tested
        # exactly as before — and this is the one way two users can coexist.
        ub = conn.execute(text("""
            INSERT INTO users (username, email, password_hash, is_active, deleted_at)
            VALUES ('rls_test_b', 'b@rls.test', 'fake_hash', true, now())
            RETURNING id
        """)).scalar()

        # Connections (encrypted_password is a fake blob — RLS doesn't decrypt)
        ca = conn.execute(text("""
            INSERT INTO user_database_connections
                (user_id, connection_name, db_type, host, port, username,
                 encrypted_password, default_database)
            VALUES (:u, 'rls_test_a_conn', 'postgresql', 'h', 5432, 'u',
                    'fake_blob', 'db')
            RETURNING id
        """), {"u": ua}).scalar()
        cb = conn.execute(text("""
            INSERT INTO user_database_connections
                (user_id, connection_name, db_type, host, port, username,
                 encrypted_password, default_database)
            VALUES (:u, 'rls_test_b_conn', 'postgresql', 'h', 5432, 'u',
                    'fake_blob', 'db')
            RETURNING id
        """), {"u": ub}).scalar()

        # Generated APIs
        conn.execute(text("""
            INSERT INTO generated_apis
                (user_id, connection_id, api_name, schema_name, table_name,
                 base_path, version, enabled_methods, auth_type, default_format)
            VALUES (:u, :c, 'rls_test_a_api', 'public', 'users',
                    '/api/rls_test/a', 1, ARRAY['GET'], 'none', 'json')
        """), {"u": ua, "c": ca})
        conn.execute(text("""
            INSERT INTO generated_apis
                (user_id, connection_id, api_name, schema_name, table_name,
                 base_path, version, enabled_methods, auth_type, default_format)
            VALUES (:u, :c, 'rls_test_b_api', 'public', 'users',
                    '/api/rls_test/b', 1, ARRAY['GET'], 'none', 'json')
        """), {"u": ub, "c": cb})

    print(f"[setup] created test users (ids {ua}, {ub}) with 1 connection + 1 API each\n")

    # AUDIT: every table with a `user_id` column MUST have RLS enabled.
    # The exemption list below is intentional and documented in
    # migrations/015_add_rls_policies.sql + tasks/RLS_ROLLOUT.md. If you add
    # a new multi-tenant table, ADD AN RLS POLICY for it in a new migration —
    # do NOT extend this exemption list without a written justification.
    EXEMPT_NO_RLS_NEEDED = {
        "users",                # pre-auth lookups; app-layer authz only
        "rate_limit_attempts",  # per-IP key, not per-user
        # scheduled_job_runs has no user_id column but DOES have RLS via a
        # subquery on its parent scheduled_jobs; still flagged by has_user_id
        # check below, which is correct (no-user_id branch).
    }
    with admin.connect() as conn:
        rows = conn.execute(text("""
            SELECT t.table_name,
                   (c.column_name IS NOT NULL) AS has_user_id,
                   pgc.relrowsecurity AS has_rls
            FROM information_schema.tables t
            JOIN pg_class pgc
                  ON pgc.relname = t.table_name AND pgc.relkind = 'r'
            LEFT JOIN information_schema.columns c
                  ON c.table_schema = t.table_schema
                 AND c.table_name = t.table_name
                 AND c.column_name = 'user_id'
            WHERE t.table_schema = 'public'
              AND t.table_type   = 'BASE TABLE'
              AND t.table_name NOT LIKE 'api_logs_%'  -- partition children
            ORDER BY t.table_name
        """)).fetchall()
    violations = [
        r[0] for r in rows
        if r[1]                            # has user_id
        and not r[2]                       # no RLS
        and r[0] not in EXEMPT_NO_RLS_NEEDED
    ]
    if violations:
        fail(
            f"AUDIT FAIL — these tables have a `user_id` column but no RLS:\n"
            f"  {violations}\n"
            f"Add a policy in a migration, or add the table to EXEMPT_NO_RLS_NEEDED\n"
            f"with a written reason in this file."
        )
    ok(f"audit: every user_id-bearing table has RLS enabled ({len(rows)} tables checked)")

    # 1. orbix_app role attribute check
    with admin.connect() as conn:
        row = conn.execute(text(
            "SELECT rolname, rolcanlogin, rolbypassrls FROM pg_roles WHERE rolname = 'orbix_app'"
        )).fetchone()
    if not row:
        fail("orbix_app role does not exist — migration 015 not applied")
    if not row[1]:
        fail(f"orbix_app cannot login (rolcanlogin={row[1]})")
    if row[2]:
        fail(f"orbix_app has BYPASSRLS — policies would not enforce (rolbypassrls={row[2]})")
    ok("orbix_app exists with LOGIN=true, BYPASSRLS=false")

    # Build an orbix_app engine reusing the ADMIN_URL's host/port/db
    app_url = admin.url.set(username="orbix_app", password=TEST_PWD)
    app = create_engine(app_url, future=True)

    # 2. Without app.user_id → 0 rows from every protected table
    protected = [
        "generated_apis", "user_database_connections", "api_keys",
        "user_sessions",
        "table_metadata_cache", "scheduled_jobs", "scheduled_job_runs", "api_logs",
    ]
    with app.connect() as conn:
        for t in protected:
            n = conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
            if n != 0:
                fail(f"WITHOUT app.user_id: {t} returned {n} rows — RLS not enforcing")
    ok(f"WITHOUT app.user_id: all {len(protected)} protected tables return 0 rows")

    # 3. With app.user_id=ua → can see A's rows
    with app.begin() as conn:
        conn.exec_driver_sql(f"SET LOCAL app.user_id = '{ua}'")
        n_apis = conn.execute(text("SELECT COUNT(*) FROM generated_apis")).scalar()
        n_conn = conn.execute(text("SELECT COUNT(*) FROM user_database_connections")).scalar()
        if n_apis < 1:
            fail(f"As user A: expected >=1 generated_api, got {n_apis}")
        if n_conn < 1:
            fail(f"As user A: expected >=1 connection, got {n_conn}")
    ok(f"WITH app.user_id={ua}: A sees own rows (apis={n_apis}, conns={n_conn})")

    # 4. Cross-tenant: user A querying B's specific row id
    with app.begin() as conn:
        conn.exec_driver_sql(f"SET LOCAL app.user_id = '{ua}'")
        # B's connection by id — should not be visible to A
        n = conn.execute(text(
            "SELECT COUNT(*) FROM user_database_connections WHERE id = :i"
        ), {"i": cb}).scalar()
        if n != 0:
            fail(f"RLS LEAK: as user A, B's connection {cb} returned {n} rows (expected 0)")
        # And B's APIs — same check
        n = conn.execute(text(
            "SELECT COUNT(*) FROM generated_apis WHERE user_id = :u"
        ), {"u": ub}).scalar()
        if n != 0:
            fail(f"RLS LEAK: as user A, generated_apis WHERE user_id=B returned {n} rows")
    ok(f"WITH app.user_id={ua}: A cannot see B's rows (cross-tenant blocked)")

    # 5. INSERT with wrong user_id → blocked by WITH CHECK clause
    with app.connect() as conn:
        # Start a fresh txn we can roll back regardless of outcome
        try:
            with conn.begin():
                conn.exec_driver_sql(f"SET LOCAL app.user_id = '{ua}'")
                conn.execute(text("""
                    INSERT INTO generated_apis
                        (user_id, connection_id, api_name, schema_name, table_name,
                         base_path, version, enabled_methods, auth_type, default_format)
                    VALUES (:u, :c, 'rls_violation', 'public', 'users',
                            '/api/rls_test/violation', 999, ARRAY['GET'], 'none', 'json')
                """), {"u": ub, "c": cb})   # ← wrong user_id (B's, not A's)
            fail("RLS LEAK: cross-user INSERT was NOT blocked by WITH CHECK clause")
        except Exception as exc:
            # Expect a ProgrammingError mentioning new row violates row-level security
            if "row-level security" not in str(exc).lower():
                fail(f"INSERT failed but for an unexpected reason: {exc}")
    ok("cross-user INSERT blocked by WITH CHECK policy")

    # 6. Tables NOT under RLS still accessible to orbix_app (when granted)
    with app.connect() as conn:
        # users table — no RLS; SELECT should work
        n = conn.execute(text("SELECT COUNT(*) FROM users WHERE username LIKE 'rls_test_%'")).scalar()
        if n < 2:
            fail(f"orbix_app cannot see users table (got {n}, expected >=2)")
        # rate_limit_attempts — no RLS; SELECT should work
        n = conn.execute(text("SELECT COUNT(*) FROM rate_limit_attempts")).scalar()
        # any number is fine; just must not error
    ok("non-RLS tables (users, rate_limit_attempts) accessible to orbix_app")

    # 7. Defensive: SET LOCAL app.user_id = '' (empty) → 0 rows, no crash
    with app.begin() as conn:
        conn.execute(text("SET LOCAL app.user_id = ''"))
        n = conn.execute(text("SELECT COUNT(*) FROM generated_apis")).scalar()
        if n != 0:
            fail(f"empty app.user_id: expected 0 rows, got {n}")
    ok("empty app.user_id returns 0 rows (NULLIF guard works)")

    # Cleanup test data + reset orbix_app
    with admin.begin() as conn:
        conn.execute(text("DELETE FROM generated_apis WHERE base_path LIKE '/api/rls_test/%'"))
        conn.execute(text("DELETE FROM user_database_connections WHERE connection_name LIKE 'rls_test_%'"))
        conn.execute(text("DELETE FROM users WHERE username LIKE 'rls_test_%'"))
        conn.execute(text("ALTER ROLE orbix_app WITH NOLOGIN"))
        conn.execute(text("ALTER ROLE orbix_app WITH PASSWORD NULL"))
    print("\n[cleanup] test data deleted, orbix_app password cleared")
    print("\n" + "=" * 40)
    print("ALL RLS REGRESSION CHECKS PASSED ✅")


if __name__ == "__main__":
    main()
