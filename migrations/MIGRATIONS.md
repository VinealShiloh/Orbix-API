# Migrations runbook

Every file in this directory is a one-shot SQL migration, applied **in numeric order**. Each one is written to be idempotent — `IF NOT EXISTS` on every add, `IF EXISTS` on every drop — so re-running it is a no-op.

`scripts/apply_migrations.py` runs on app startup, before uvicorn accepts traffic. It applies anything not recorded in `schema_migrations`, each in its own transaction, and exits non-zero if one fails rather than booting on a half-applied schema. The manual commands below are for cases where you need to apply one out of band.

## Current state

| # | File | Does | Required by |
|---|---|---|---|
| 001 | `001_partition_api_logs.sql` | converts `api_logs` to a monthly partitioned table | partitioned logs + the maintenance loop |
| 002 | `002_add_read_only_and_sprint1.sql` | `generated_apis.is_read_only` | read-only enforcement |
| 003 | `003_add_api_versioning.sql` | `generated_apis.version` | API versioning |
| 004 | `004_add_plan_column.sql` | `users.plan` | *(pricing — reverted by 017)* |
| 005 | `005_placeholder.sql` | nothing — reserved slot, never used | — |
| 006 | `006_add_billing_columns.sql` | `users` gateway/subscription columns | *(pricing — reverted by 017)* |
| 007 | `007_add_deprecated_at.sql` | `generated_apis.deprecated_at` | deprecating old versions |
| 008 | `008_add_email_verification_tokens.sql` | `email_verification_tokens` | post-signup verification |
| 009 | `009_add_otp_to_reset_tokens.sql` | `password_reset_tokens.otp_code` | 6-digit reset codes |
| 010 | `010_add_rate_limit_attempts.sql` | `rate_limit_attempts` | multi-worker rate limiting |
| 011 | `011_add_scheduled_jobs.sql` | `scheduled_jobs`, `scheduled_job_runs` | scheduler |
| 012 | `012_scheduler_to_cache.sql` | drops webhook columns, adds `refresh_interval_seconds` | snapshot-cache scheduler |
| 013 | `013_add_user_soft_delete.sql` | `users.deleted_at` + partial index | soft-delete |
| 014 | `014_add_column_aliases.sql` | `generated_apis.column_aliases` (JSONB) | column renaming |
| 015 | `015_add_rls_policies.sql` | row-level security policies + app role | per-user isolation in the DB |
| 016 | `016_add_is_demo.sql` | `user_database_connections.is_demo` | demo rows: non-editable, operator-managed |
| 017 | `017_drop_plan_columns.sql` | **drops** `users.plan` and the five subscription/gateway columns | pricing removal, 2026-12-10 |

## How to apply

**Local dev (Postgres on `localhost:5435`, DB `Orbix`):**

```bash
# Apply all unapplied migrations in order
for f in migrations/*.sql; do
    echo "=> $f"
    psql -h localhost -p 5435 -d Orbix -f "$f"
done
```

Each file `BEGIN` + `COMMIT`s on its own, so a failure on file N doesn't leave 1..N-1 half-applied.

**Programmatic apply (via the app's engine, useful for one-off scripts):**

```python
from app.core.engine import get_platform_engine
from sqlalchemy import text
from pathlib import Path

eng = get_platform_engine()
with eng.begin() as conn:
    conn.execute(text(Path("migrations/014_add_column_aliases.sql").read_text()))
```

**Against a running deployment:**

```bash
docker compose exec -T db psql -U "$PLATFORM_DB_USER" -d "$PLATFORM_DB_NAME" \
  -f /dev/stdin < migrations/014_add_column_aliases.sql
```

Or paste the file's contents into whatever query console your database host
provides.

Apply **before** pushing code that depends on the new column. If the deploy runs code with new column references against a pre-migration DB, all reads/writes against `generated_apis` will 500 with *"column does not exist"*.

## Fresh-install path

`schema.sql` is the bootstrap: `docker-compose up` mounts it into a fresh Postgres on first start. The runner then applies every migration on top of it, deliberately — it does **not** try to guess how far a database already is, because that guess is what caused the 2026-07-03 `is_demo` incident. Re-applying against a database already at HEAD is a no-op, which is why idempotence is a hard requirement rather than a nicety.

Note that 004 and 006 add the pricing columns and 017 drops them again, so a fresh install briefly has columns it ends without. Harmless, and the cost of keeping applied history honest instead of rewriting it.

## Verification queries

After applying any migration, run a smoke check:

```sql
-- 014
SELECT column_name, data_type FROM information_schema.columns
WHERE table_name = 'generated_apis' AND column_name = 'column_aliases';
-- expected: ('column_aliases', 'jsonb')

-- 013
SELECT column_name FROM information_schema.columns
WHERE table_name = 'users' AND column_name = 'deleted_at';
-- expected: ('deleted_at',)
```

## Adding a new migration

1. New file: `migrations/0NN_<short_name>.sql`, NN = next number
2. Wrap in `BEGIN; ... COMMIT;`
3. Every `ALTER TABLE ... ADD COLUMN`: use `IF NOT EXISTS`
4. Every `CREATE INDEX`: use `IF NOT EXISTS`
5. Mirror the change in `schema.sql` so fresh installs get it
6. Add a row to the table above — with the real filename; a table listing files that do not exist is worse than no table
7. Verify both paths: fresh `schema.sql` + every migration, and an old database + the new migration alone

## Rollback strategy

There is no automated rollback. If a migration goes wrong on production:
1. Take a snapshot or `pg_dump` before applying
2. If it breaks: restore the snapshot

Migrations that only ADD columns/indexes are safe to leave applied; the new code path simply falls back to defaults when the column is absent (in our case, `column_aliases or {}`).
