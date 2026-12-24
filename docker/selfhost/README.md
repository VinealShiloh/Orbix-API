# OrbixAPI — Self-Hosted Docker Image

All-in-one container: Postgres + FastAPI + supervisor. One image, two
volumes, one command.

## Quick start

```bash
# Pull the pre-built image from GHCR (published on every green main build)
docker pull ghcr.io/vinealshiloh/orbix:selfhost

# Run
docker run -d --name orbix \
    -p 8000:8000 \
    -v orbix-data:/var/lib/postgresql/data \
    -v orbix-secrets:/app/secrets \
    ghcr.io/vinealshiloh/orbix:selfhost

# Or with docker-compose (recommended)
docker compose -f docker-compose.selfhost.yml up -d
```

Prefer to build locally? Skip the pull:

```bash
docker build -f Dockerfile.selfhost -t ghcr.io/vinealshiloh/orbix:selfhost .
```

### Tags

| Tag                          | Purpose                                  |
|------------------------------|------------------------------------------|
| `:selfhost`                  | Rolling latest. Auto-updated on every green main build. |
| `:selfhost-<git-sha>`        | Immutable pin. Use in production for reproducibility. |

GHCR is the canonical source.

Open <http://localhost:8000>.

## What's inside

| Process    | User       | Port       | Notes                                |
|------------|------------|------------|--------------------------------------|
| supervisor | root (PID1)| —          | Reaps children, restarts on crash    |
| postgres   | postgres   | 127.0.0.1:5432 | Never reachable outside container |
| redis      | redis      | 127.0.0.1:6379 | Snapshot cache (ephemeral, 256MB cap, LRU). Powers scheduled queries. |
| uvicorn    | appuser    | 0.0.0.0:8000 | The app itself                     |

### Why Redis is ephemeral

The bundled Redis runs with `--save ""` and `--appendonly no` — it never
writes to disk. On container restart the cache is empty; the next
scheduled-job tick refills it (within `refresh_interval × 1.5` seconds).
Your **data** lives in Postgres which IS persisted; the **cache** is
a transient performance layer that can be lost without affecting
correctness. This matches how every production Redis cache should be
treated.

## Auto-generated secrets

On first boot the entrypoint generates and persists three secrets to
`/app/secrets/`:

| File                       | Purpose                                       |
|----------------------------|-----------------------------------------------|
| `.orbix_db_password`       | Local Postgres password (never leaves the container) |
| `.orbix_session_secret`    | SESSION_SECRET_KEY                             |
| `.orbix_encryption_key`    | DB_ENCRYPTION_KEY (column-level crypto)        |

These live in the `orbix-secrets` volume, so they persist across `docker stop`
+ `docker rm` cycles. Without that volume the container cannot start again on
existing data, and saved connection passwords cannot be decrypted. Back up both
volumes.

## Persistence

```bash
# Back up
docker run --rm \
    -v orbix-data:/data \
    -v "$PWD":/backup \
    alpine tar czf /backup/orbix-data-$(date +%F).tar.gz /data

# Back up the keys too, and store them separately from the data
docker run --rm \
    -v orbix-secrets:/data \
    -v "$PWD":/backup \
    alpine tar czf /backup/orbix-secrets-$(date +%F).tar.gz /data

# Restore
docker run --rm \
    -v orbix-data:/data \
    -v "$PWD":/backup \
    alpine sh -c "cd /data && tar xzf /backup/orbix-data-2026-06-06.tar.gz --strip-components=1"
```

## Upgrades

```bash
docker compose -f docker-compose.selfhost.yml pull
docker compose -f docker-compose.selfhost.yml up -d
```

The entrypoint detects the existing data dir and skips first-boot init
on every restart, so upgrades preserve all your data.

> **Note:** Database migrations across versions aren't yet automatic in
> self-hosted mode. Today, fresh installs apply `schema.sql` which is
> always up-to-date. Upgrades within the same schema version are safe;
> upgrades that introduce new tables require running the new migration
> manually (`docker exec orbix psql -h 127.0.0.1 -U orbix orbix -f
> /app/migrations/XXX.sql`). Automated cross-version migrations are in
> the roadmap.

## Health + logs

```bash
# Health
curl http://localhost:8000/health
# → {"status":"healthy","database":"connected"}

# All logs (postgres + uvicorn + supervisor)
docker logs -f orbix

# Just postgres
docker exec orbix tail -f /var/log/postgresql/postgresql-15-main.log

# Process status
docker exec orbix supervisorctl status
```

## Troubleshooting

**Container exits immediately:**
- Check `docker logs orbix`. Usually a permissions issue on the mounted
  volume — the entrypoint chown's `/var/lib/postgresql/` but if the host
  bind-mount uses a different UID this can collide. Use a named volume
  instead of a bind mount.

**`/health` returns 500 with `database not connected`:**
- Postgres failed to start or never accepted connections. Check
  `docker exec orbix tail -f /var/log/supervisor/supervisord.log` and
  the postgres logs.

**Cache (Redis) not refreshing for scheduled jobs:**
```bash
# Confirm Redis is reachable from inside the container
docker exec orbix redis-cli ping
# Should print: PONG

# Inspect a snapshot directly (replace API_ID with a real ID)
docker exec orbix redis-cli get orbix:snap_meta:1

# Watch which scheduler jobs have populated the cache
docker exec orbix redis-cli keys 'orbix:snapshot:*'
```

If `redis-cli ping` returns `PONG` but the API still serves with no
`X-Cache: HIT` header, the issue is upstream — usually no scheduled job
exists for that API yet. Create one from the generator page.

## How this differs from the hosted image

| Aspect              | `Dockerfile` (SaaS) | `Dockerfile.selfhost`            |
|---------------------|---------------------|----------------------------------|
| Postgres            | External (managed)  | Bundled in container              |
| Redis               | External (managed)  | Bundled in container (ephemeral)  |
| Process supervisor  | None (uvicorn=PID1) | `supervisord` (manages 3 procs)   |
| Image size          | ~250 MB             | ~510 MB                           |
| First-boot init     | None                | initdb + schema.sql               |
