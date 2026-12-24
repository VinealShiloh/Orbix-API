#!/usr/bin/env bash
# =============================================================
# OrbixAPI — Self-Hosted Entrypoint
#
# Runs as PID 1 the first time the container starts. Responsibilities:
#   1. If $PGDATA is empty (fresh install), initdb + create the orbix
#      database with a random password persisted to a marker file.
#   2. Apply schema.sql to load the full self-contained schema.
#   3. Hand off to supervisord (which runs Postgres + uvicorn).
#
# On subsequent boots (volume already initialized), it skips init and
# goes straight to supervisord. The persisted DB password is read back
# from the marker file so the app's PLATFORM_DB_PASSWORD env var
# matches what Postgres expects.
#
# All output goes to stdout/stderr → visible in `docker logs`.
# =============================================================
set -euo pipefail

PGDATA="${PGDATA:-/var/lib/postgresql/data}"
PG_BIN="/usr/lib/postgresql/15/bin"
DB_NAME="${PLATFORM_DB_NAME:-orbix}"
DB_USER="${PLATFORM_DB_USER:-orbix}"

# Secrets directory — its own volume, so recreating the container keeps them
# and they aren't mixed with DB files.
SECRETS_DIR="/app/secrets"
DB_PASSWORD_FILE="${SECRETS_DIR}/.orbix_db_password"
SESSION_SECRET_FILE="${SECRETS_DIR}/.orbix_session_secret"
ENCRYPTION_KEY_FILE="${SECRETS_DIR}/.orbix_encryption_key"

log() { echo "[orbix-entrypoint] $*"; }

# Generate a secret if absent. Idempotent — once created, persists for the
# lifetime of the volume.
ensure_secret() {
    local path="$1"
    if [ ! -s "$path" ]; then
        openssl rand -hex 32 > "$path"
        chmod 600 "$path"
        chown postgres:postgres "$path"
        log "Generated $(basename $path)"
    fi
}

# Ensure the postgres user owns the data dir even when it was just
# created from a fresh volume mount (Docker may have left it root-owned).
chown -R postgres:postgres /var/lib/postgresql
mkdir -p /var/run/postgresql
chown postgres:postgres /var/run/postgresql

# ── Phase 1: first-boot initialization ───────────────────────────────
if [ ! -s "$PGDATA/PG_VERSION" ]; then
    log "Fresh data directory detected — running first-boot init"

    # Generate a random local-Postgres password and persist it. The
    # password never leaves the container — Postgres listens only on
    # 127.0.0.1 — but using a fresh one per install is good hygiene.
    if [ ! -f "$DB_PASSWORD_FILE" ]; then
        openssl rand -base64 32 | tr -d '\n' > "$DB_PASSWORD_FILE"
        chmod 600 "$DB_PASSWORD_FILE"
        chown postgres:postgres "$DB_PASSWORD_FILE"
        log "Generated local DB password ($DB_PASSWORD_FILE)"
    fi
    DB_PASSWORD="$(cat $DB_PASSWORD_FILE)"

    # initdb — must run as the postgres user, not root.
    log "Running initdb…"
    su postgres -c "$PG_BIN/initdb -D $PGDATA --auth-local=trust --auth-host=md5 --encoding=UTF8 --locale=C"

    # Lock down listen address — bundled Postgres should never accept
    # connections from outside the container.
    echo "listen_addresses = '127.0.0.1'" >> "$PGDATA/postgresql.conf"
    echo "max_connections = 100"          >> "$PGDATA/postgresql.conf"

    # Start Postgres temporarily so we can create the DB + apply schema.
    log "Starting Postgres for one-shot setup…"
    su postgres -c "$PG_BIN/pg_ctl -D $PGDATA -l /tmp/pg-firstboot.log -o '-c listen_addresses=127.0.0.1' start"

    # Wait until it's accepting connections.
    for _ in $(seq 1 30); do
        if pg_isready -h 127.0.0.1 -q; then break; fi
        sleep 1
    done
    if ! pg_isready -h 127.0.0.1 -q; then
        log "FAILED: Postgres never came up. Log dump:"
        cat /tmp/pg-firstboot.log >&2 || true
        exit 1
    fi

    # The postgres user connects over the local socket (--auth-local=trust);
    # it has no password, so TCP would refuse it.
    # Create the orbix role + database. \gexec hack to inject the
    # generated password without going through psql's variable parser.
    log "Creating orbix role + database…"
    su postgres -c "psql -d postgres -c \"CREATE USER $DB_USER WITH PASSWORD '$DB_PASSWORD';\""
    su postgres -c "psql -d postgres -c \"CREATE DATABASE $DB_NAME OWNER $DB_USER;\""
    # schema.sql creates orbix_app only if missing. Creating it here means the
    # orbix user never needs CREATEROLE, which on Postgres 15 is close to superuser.
    su postgres -c "psql -d postgres -c \"CREATE ROLE orbix_app NOLOGIN;\""

    # Apply schema.sql as the orbix user.
    log "Applying schema.sql…"
    PGPASSWORD="$DB_PASSWORD" psql -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 -f /app/schema.sql > /tmp/schema-apply.log 2>&1 || {
        log "schema.sql failed; log:"
        tail -40 /tmp/schema-apply.log >&2
        exit 1
    }
    log "Schema applied OK"

    # Demo database. Needs CREATE DATABASE and CREATE ROLE, so it runs as
    # postgres rather than the orbix user. Same seed the compose deploy
    # mounts into docker-entrypoint-initdb.d — one file, both deploys.
    log "Seeding demo database…"
    su postgres -c "psql -d postgres -v ON_ERROR_STOP=1 -f /app/demo_db_seed.sql" > /tmp/demo-seed.log 2>&1 || {
        log "demo seed failed; log:"
        tail -40 /tmp/demo-seed.log >&2
        exit 1
    }
    log "Demo database seeded OK"

    # Shut Postgres down — supervisord will start it fresh as the
    # supervised process.
    log "Stopping one-shot Postgres; supervisord will take over"
    su postgres -c "$PG_BIN/pg_ctl -D $PGDATA stop -m fast"
else
    log "Existing data directory found at $PGDATA — skipping init"
    DB_PASSWORD="$(cat $DB_PASSWORD_FILE)"
fi

# Ensure the two app-level secrets exist (session signing key + DB column
# encryption key). These can be generated AFTER the DB init phase — they
# don't touch Postgres.
ensure_secret "$SESSION_SECRET_FILE"
ensure_secret "$ENCRYPTION_KEY_FILE"

# ── Phase 2: hand off to supervisord ─────────────────────────────────
# supervisord becomes PID 1 (replaces this shell). It reads secrets we
# loaded above via env vars and propagates them to uvicorn through the
# [program:uvicorn] environment= line in supervisord.conf.
export PLATFORM_DB_PASSWORD="$DB_PASSWORD"
export SESSION_SECRET_KEY="$(cat $SESSION_SECRET_FILE)"
export DB_ENCRYPTION_KEY="$(cat $ENCRYPTION_KEY_FILE)"

log "Starting supervisord (manages postgres + uvicorn)"
exec supervisord -c /etc/supervisor/supervisord.conf
