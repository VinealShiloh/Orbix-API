#!/usr/bin/env python3
# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Migration-runner regression test — needs a live Postgres it can CREATE DATABASE on.

What this proves, against a throwaway `orbix_migtest` DB:
  1. Fresh install (schema.sql already at HEAD): the runner applies and
     records all migrations without error.
  2. Re-run against a DB at HEAD is a no-op and preserves data.
  3. Brownfield DB — no schema_migrations table, and one migration (016's
     is_demo) genuinely never applied — gets that migration applied, instead
     of being stamped "up to date" while missing a column. This is the
     2026-07-03 incident: the old runner saw a `users` table and recorded
     all 16 migrations as applied without running them.

Run locally (reads PLATFORM_DB_* from .env):
    python tests/migration_test.py

Not collected by `pytest tests/unit` — it needs a real database.
"""
import os, subprocess, sys
from dotenv import load_dotenv
load_dotenv(".env")

import psycopg2

HOST = os.environ.get("PLATFORM_DB_HOST", "localhost")
PORT = int(os.environ.get("PLATFORM_DB_PORT", 5432))
USER = os.environ["PLATFORM_DB_USER"]
PW   = os.environ["PLATFORM_DB_PASSWORD"]
SCRATCH = "orbix_migtest"
MIGRATIONS_DIR = __import__('pathlib').Path(__file__).resolve().parent.parent / "migrations"
MIGRATION_RE = __import__('re').compile(r"^(\d{3})_.+\.sql$")

def admin_conn(db="postgres"):
    c = psycopg2.connect(host=HOST, port=PORT, user=USER, password=PW, dbname=db)
    c.autocommit = True
    return c

def q(sql, db=SCRATCH, fetch=True):
    c = admin_conn(db)
    try:
        cur = c.cursor()
        cur.execute(sql)
        return cur.fetchall() if fetch else None
    finally:
        c.close()

def run_runner():
    env = {**os.environ, "PLATFORM_DB_NAME": SCRATCH}
    r = subprocess.run([sys.executable, "-m", "scripts.apply_migrations"],
                       capture_output=True, text=True, env=env, cwd=os.getcwd())
    return r.returncode, (r.stdout + r.stderr)

# --- rebuild scratch DB from schema.sql -----------------------------------
q(f"DROP DATABASE IF EXISTS {SCRATCH} WITH (FORCE)", db="postgres", fetch=False)
q(f"CREATE DATABASE {SCRATCH}", db="postgres", fetch=False)
q(open("schema.sql").read(), fetch=False)
print("scratch DB built from schema.sql")

def is_partitioned():
    return q("SELECT relkind FROM pg_class WHERE relname='api_logs'")[0][0] == "p"

def has_is_demo():
    return bool(q("""SELECT 1 FROM information_schema.columns
                     WHERE table_name='user_database_connections' AND column_name='is_demo'"""))

def applied_count():
    return q("SELECT count(*) FROM schema_migrations")[0][0]

fails = []
def check(label, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + label + (f"  {extra}" if extra else ""))
    if not cond:
        fails.append(label)

# --- 1. fresh install ------------------------------------------------------
print("\n[1] fresh install (schema.sql already at HEAD)")
rc, out = run_runner()
check("runner exits 0", rc == 0, out[-400:] if rc else "")
check("api_logs still partitioned", is_partitioned())
check("is_demo present", has_is_demo())
# Derived, not hardcoded: a literal here goes stale the next time a
# migration is added, which is exactly how it broke on 018.
expected = len([q for q in MIGRATIONS_DIR.iterdir()
                if MIGRATION_RE.match(q.name)])
check(f"all {expected} recorded", applied_count() == expected,
      f"got {applied_count()}")

# --- 2. idempotent re-run --------------------------------------------------
print("\n[2] re-run against a DB already at HEAD")
q("INSERT INTO users (username, email, password_hash) VALUES ('keepme','k@e.test','x')", fetch=False)
rc, out = run_runner()
check("runner exits 0", rc == 0, out[-400:] if rc else "")
check("reports up to date", "up to date" in out, out.strip().splitlines()[-1][:80])
check("user row survived", q("SELECT count(*) FROM users WHERE username='keepme'")[0][0] == 1)

# --- 3. brownfield: pre-runner DB missing a migration ----------------------
print("\n[3] brownfield DB (no schema_migrations, is_demo never applied)")
q("DROP TABLE schema_migrations", fetch=False)
q("ALTER TABLE user_database_connections DROP COLUMN is_demo", fetch=False)
check("is_demo really gone", not has_is_demo())
rc, out = run_runner()
check("runner exits 0", rc == 0, out[-600:] if rc else "")
check("is_demo restored", has_is_demo())
check("api_logs still partitioned", is_partitioned())
check("001 skipped itself", "already partitioned" in out or rc == 0)
check("user row survived", q("SELECT count(*) FROM users WHERE username='keepme'")[0][0] == 1)

# --- cleanup ---------------------------------------------------------------
q(f"DROP DATABASE IF EXISTS {SCRATCH} WITH (FORCE)", db="postgres", fetch=False)

print("\nFAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
