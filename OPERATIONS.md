# Operations

> Runbooks. Procedures that were actually run — anything never executed is
> marked UNVERIFIED. Replaced in place.
>
> Supersedes `CI_staging.MD`, `tasks/BACKUPS.md`, `tasks/STAGING.md`,
> `tasks/MONITORING.md` and `tasks/RLS_ROLLOUT.md`.

## Deploy

Railway, from `main`. Prod auto-deploy is **disabled** — promotion is explicit.
Migrations auto-apply at boot (`17602ad`).

**Verify:** `GET /health` returns OK with DB connectivity.
**Rollback:** redeploy the previous commit from the Railway dashboard.

### A failed migration stops the boot, on purpose

`scripts/apply_migrations.py` runs before uvicorn accepts traffic. Any
migration error exits non-zero and the app does not start. **A container that
will not boot after a deploy is the designed behaviour, not a second fault** —
read the logs for `MIGRATION FAILURE` before assuming anything else is wrong,
and do not try to start the app around it. Booting on a half-applied schema is
what the 2026-07-03 incident was.

It also never guesses how far an existing database has got: against a DB
predating the runner it creates `schema_migrations` and applies everything on
disk. Every migration is written to be safe to re-run, so re-applying against a
DB already at HEAD is a no-op. The guess is what caused the incident — the
runner saw a `users` table, recorded 16 migrations as applied without running
them, and reported success against a schema missing `is_demo`.

Migrations use the bypass-role URL: DDL needs owner privileges, not the
RLS-enforced app role.

### Railway gotchas — all learned the hard way, details in `LESSONS.md`

- The app must listen on `$PORT`. Exec-form `CMD` does not expand env vars; use
  shell form.
- `--proxy-headers --forwarded-allow-ips=*`, and read the first
  `X-Forwarded-For` value in rate limiters — `request.client.host` returns the
  internal load balancer (100.64.x.x).
- The displayed `POSTGRES_PASSWORD` can drift from the role's actual password.
  Set it explicitly with `ALTER USER` and verify with psql before wiring the app.
- `CREATE ROLE` is not idempotent across service recreates — the role survives
  on the data volume. Use the `DO $$ ... IF NOT EXISTS ... ELSE ALTER ... $$`
  form.

## Backup and restore

```bash
pg_dump --format=plain --no-owner --no-acl "$DATABASE_URL" | gzip > backup.sql.gz
gunzip -c backup.sql.gz | psql -v ON_ERROR_STOP=1 "$TARGET_URL"
```

Verify with pre/post `md5(string_agg(...))` over `users`.

**Last drill:** 2026-06-02, local Postgres 18.3 — **PASS.** Applied
`schema.sql`, inserted a canary user, dumped, dropped the database, recreated
and restored. Checksums matched exactly.
**Next drill due:** overdue — was scheduled for 2026-10-01.

> A backup procedure that has never been restored is not a backup procedure.

## Staging

**URL:** `https://orbix-staging.up.railway.app`
**Services:** `postgres-staging` + `orbix-staging`
**Stand-up:** apply `schema.sql`, create the `orbix_app` role, seed users, run
the smoke script.
**Last stand-up:** 2026-06-03 — **PASS**, smoke 6/6 green. First run took ~3h
hitting every gotcha above; a repeat should take ~30 min.

Run smoke scripts from a laptop, not from inside the container —
`python:3.13-slim` has no `curl`.

## Container images

Multi-arch self-host image publishes to GHCR on every green `main` (`8b8159c`).
Two Dockerfiles: `Dockerfile` (app) and `Dockerfile.selfhost` (all-in-one,
currently bundling Redis — removed in Sprint 1).

## Monitoring

| Signal | Where |
|---|---|
| App + DB connectivity | `GET /health` |
| Redis | `/monitoring/redis-status` *(removed in Sprint 1)* |
| Request volume and latency | `api_logs`, partitioned on `timestamp` |

`api_logs` partitions are maintained by a background loop (migration 001).
Query on `timestamp`, never `created_at`.

## Row-level security

Migration 015 added RLS policies and the `orbix_app` role; services were
refactored onto `user_scoped_transaction` in `2fb9d32`. Migration 015 is
portable across database names and psycopg2-safe — note that psycopg2 scans the
entire SQL string for `%`, including inside `--` comments.

Sprint 2 deletes the application database, which removes the tenancy RLS
protects.

## Incidents

Full analysis in `LESSONS.md`.

| Date | Symptom | Root cause |
|---|---|---|
| 2026-07-03 | Databases/APIs sidebar links silently bounced to `/dashboard`; every `/connections/` and `/generator` request had returned 500 for weeks | prod missing migration 016, hidden by a swallow-and-redirect antipattern |
