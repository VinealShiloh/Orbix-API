-- ============================================================
-- OrbixAPI — Database Schema
-- Version: 1.2.0  (2026-06-02 — includes RLS + scheduler + rate limiter)
--
-- Usage (fresh install — the recommended path):
--   psql -U <user> -d <dbname> -f schema.sql
--   # then optionally:
--   #   ALTER ROLE orbix_app WITH LOGIN PASSWORD '<random>';
--   #   to activate row-level security enforcement (see RLS section below).
--
-- This file is the SOURCE OF TRUTH for fresh installs. Every migration
-- under migrations/*.sql up through 015 is mirrored here so a single
-- `psql -f schema.sql` produces the same final schema as applying all
-- migrations sequentially. For existing installs, keep using migrations/.
--
-- Migrations included in this file:
--   001 partitioned api_logs   002 api_keys           003 sessions meta
--   004 password_reset         005 email_verify       006 billing cols
--   007 api versioning         008 admin              009 OTP on reset
--   010 rate_limit_attempts    011 scheduled_jobs     012 scheduler cache cols
--   013 user soft-delete       014 column_aliases     015 RLS policies + role
-- ============================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Drop all tables in reverse dependency order (clean reinstall)
DROP TABLE IF EXISTS scheduled_job_runs       CASCADE;
DROP TABLE IF EXISTS scheduled_jobs           CASCADE;
DROP TABLE IF EXISTS rate_limit_attempts      CASCADE;
DROP TABLE IF EXISTS table_metadata_cache     CASCADE;
DROP TABLE IF EXISTS api_logs                 CASCADE;
DROP TABLE IF EXISTS email_verification_tokens CASCADE;
DROP TABLE IF EXISTS api_keys                 CASCADE;
DROP TABLE IF EXISTS generated_apis           CASCADE;
DROP TABLE IF EXISTS user_sessions            CASCADE;
DROP TABLE IF EXISTS password_reset_tokens    CASCADE;
DROP TABLE IF EXISTS user_database_connections CASCADE;
DROP TABLE IF EXISTS users                    CASCADE;

-- ============================================================
-- USERS
-- ============================================================
CREATE TABLE users (
    id            SERIAL PRIMARY KEY,
    username      VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    email         VARCHAR(255) UNIQUE NOT NULL,
    full_name     VARCHAR(255),
    is_active     BOOLEAN DEFAULT TRUE,
    is_admin      BOOLEAN DEFAULT FALSE,
    email_verified BOOLEAN DEFAULT FALSE,
    created_at    TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at    TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    last_login_at TIMESTAMP WITH TIME ZONE,

    -- Soft delete (migration 013): NULL = active, timestamp = deleted (blocked)
    deleted_at                   TIMESTAMP WITH TIME ZONE,

    CONSTRAINT username_min_length CHECK (LENGTH(username) >= 3),
    CONSTRAINT username_format     CHECK (username ~ '^[a-zA-Z0-9_-]+$'),
    CONSTRAINT email_format        CHECK (email ~* '^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')
);

CREATE INDEX idx_users_username ON users(username);
CREATE INDEX idx_users_email    ON users(email);
CREATE INDEX idx_users_deleted_at ON users(deleted_at) WHERE deleted_at IS NOT NULL;

-- ============================================================
-- USER DATABASE CONNECTIONS
-- ============================================================
CREATE TABLE user_database_connections (
    id                    SERIAL PRIMARY KEY,
    user_id               INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    connection_name       VARCHAR(255) NOT NULL,
    db_type               VARCHAR(50)  NOT NULL DEFAULT 'postgresql',
    host                  VARCHAR(255) NOT NULL,
    port                  INTEGER      NOT NULL DEFAULT 5432,
    username              VARCHAR(255) NOT NULL,
    encrypted_password    TEXT         NOT NULL,
    default_database      VARCHAR(255),
    is_default            BOOLEAN DEFAULT FALSE,
    is_active             BOOLEAN DEFAULT TRUE,
    -- Migration 016: rows auto-attached from DEMO_DB_* env vars get is_demo=true.
    -- The Free-tier cap excludes these; UI hides edit/delete on them; the
    -- backend refuses PUT against them.
    is_demo               BOOLEAN NOT NULL DEFAULT FALSE,
    last_connected_at     TIMESTAMP WITH TIME ZONE,
    last_connection_status VARCHAR(50) DEFAULT 'unknown',
    last_error_message    TEXT,
    connection_test_count INTEGER DEFAULT 0,
    -- Migration 018: what the connecting role may do, read at test time.
    -- Reporting only; a write-capable role is shown, never refused.
    role_privileges       JSONB,
    role_privileges_checked_at TIMESTAMP WITH TIME ZONE,
    created_at            TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at            TIMESTAMP WITH TIME ZONE DEFAULT NOW(),

    CONSTRAINT unique_user_connection UNIQUE(user_id, connection_name),
    CONSTRAINT valid_connection_status CHECK (
        last_connection_status IN ('connected', 'failed', 'unknown')
    )
);
CREATE INDEX idx_user_db_connections_is_demo
    ON user_database_connections(is_demo) WHERE is_demo = TRUE;

CREATE INDEX idx_user_db_connections_user ON user_database_connections(user_id);

-- ============================================================
-- PASSWORD RESET TOKENS
-- ============================================================
CREATE TABLE password_reset_tokens (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token      VARCHAR(255) UNIQUE NOT NULL,
    otp_code   VARCHAR(6),
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at    TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX idx_password_reset_token  ON password_reset_tokens(token)      WHERE used_at IS NULL;
CREATE INDEX idx_password_reset_user   ON password_reset_tokens(user_id);
CREATE INDEX idx_password_reset_expiry ON password_reset_tokens(expires_at) WHERE used_at IS NULL;

-- ============================================================
-- EMAIL VERIFICATION TOKENS
-- ============================================================
CREATE TABLE email_verification_tokens (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token      VARCHAR(255) UNIQUE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at    TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX idx_email_verify_token  ON email_verification_tokens(token)      WHERE used_at IS NULL;
CREATE INDEX idx_email_verify_user   ON email_verification_tokens(user_id);
CREATE INDEX idx_email_verify_expiry ON email_verification_tokens(expires_at) WHERE used_at IS NULL;

-- ============================================================
-- USER SESSIONS
-- ============================================================
CREATE TABLE user_sessions (
    id            SERIAL PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_token VARCHAR(255) UNIQUE NOT NULL,
    ip_address    INET,
    user_agent    TEXT,
    expires_at    TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at    TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    last_activity TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX idx_user_sessions_token  ON user_sessions(session_token);
CREATE INDEX idx_user_sessions_user   ON user_sessions(user_id);
CREATE INDEX idx_user_sessions_expiry ON user_sessions(expires_at);

-- ============================================================
-- API KEYS
-- ============================================================
CREATE TABLE api_keys (
    id                   SERIAL PRIMARY KEY,
    user_id              INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key_hash             VARCHAR(255) UNIQUE NOT NULL,
    key_prefix           VARCHAR(20)  NOT NULL,
    name                 VARCHAR(255),
    scopes               TEXT[],
    rate_limit_per_minute INTEGER DEFAULT 100,
    rate_limit_per_hour   INTEGER DEFAULT 5000,
    expires_at           TIMESTAMP WITH TIME ZONE,
    is_active            BOOLEAN DEFAULT TRUE,
    last_used_at         TIMESTAMP WITH TIME ZONE,
    last_used_ip         INET,
    usage_count          BIGINT DEFAULT 0,
    created_at           TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    revoked_at           TIMESTAMP WITH TIME ZONE,
    revoked_reason       TEXT
);

CREATE INDEX idx_api_keys_user   ON api_keys(user_id);
CREATE INDEX idx_api_keys_hash   ON api_keys(key_hash);
CREATE INDEX idx_api_keys_active ON api_keys(is_active) WHERE is_active = TRUE;

-- ============================================================
-- GENERATED APIS
-- base_path is globally unique — enforced here and at service layer
-- ============================================================
CREATE TABLE generated_apis (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    connection_id   INTEGER NOT NULL REFERENCES user_database_connections(id) ON DELETE CASCADE,
    api_name        VARCHAR(255) NOT NULL,
    schema_name     VARCHAR(255) NOT NULL,
    table_name      VARCHAR(255) NOT NULL,
    base_path       VARCHAR(255) NOT NULL UNIQUE,
    version         INTEGER      NOT NULL DEFAULT 1,
    enabled_methods TEXT[]      DEFAULT ARRAY['GET'],
    auth_type       VARCHAR(50) DEFAULT 'none',
    allowed_columns TEXT[]      DEFAULT NULL,
    column_aliases  JSONB       DEFAULT NULL,  -- migration 014 — {orig: alias} map
    default_format  VARCHAR(10) NOT NULL DEFAULT 'json',
    is_active       BOOLEAN DEFAULT TRUE,
    is_read_only    BOOLEAN NOT NULL DEFAULT FALSE,
    graphql_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    deprecated_at   TIMESTAMP WITH TIME ZONE DEFAULT NULL,  -- migration 007
    created_at      TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at      TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX idx_generated_apis_user       ON generated_apis(user_id);
CREATE INDEX idx_generated_apis_path       ON generated_apis(base_path);
CREATE INDEX idx_generated_apis_active     ON generated_apis(is_active) WHERE is_active = TRUE;
CREATE INDEX idx_generated_apis_version    ON generated_apis(user_id, connection_id, schema_name, table_name);
CREATE INDEX idx_generated_apis_deprecated ON generated_apis(user_id, deprecated_at) WHERE deprecated_at IS NOT NULL;

-- ============================================================
-- API LOGS  (monthly range-partitioned by timestamp)
--
-- Monthly partitions (api_logs_YYYY_MM) are created automatically
-- by app/utils/partition_manager.py at startup and nightly.
-- The default partition catches any rows that arrive before
-- the named partition is created.
--
-- Note: PostgreSQL requires the partition key (timestamp) to be
-- part of every PRIMARY KEY on a partitioned table.
-- Note: FKs from partitioned tables to regular tables are not
-- supported for non-partition-key columns, so api_id is a soft
-- reference enforced at the application layer.
-- ============================================================
CREATE TABLE api_logs (
    id                  BIGSERIAL,
    user_id             INTEGER REFERENCES users(id)    ON DELETE SET NULL,
    api_key_id          INTEGER REFERENCES api_keys(id) ON DELETE SET NULL,
    api_id              INTEGER,   -- soft ref to generated_apis.id
    method              VARCHAR(10) NOT NULL,
    path                TEXT        NOT NULL,
    query_params        JSONB,
    request_body        JSONB,
    status_code         INTEGER NOT NULL,
    response_time_ms    INTEGER,
    response_size_bytes INTEGER,
    error_message       TEXT,
    ip_address          INET,
    user_agent          TEXT,
    timestamp           TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,

    PRIMARY KEY (id, timestamp),
    CONSTRAINT valid_http_method CHECK (
        method IN ('GET','POST','PUT','PATCH','DELETE','OPTIONS','HEAD')
    ),
    CONSTRAINT valid_status_code CHECK (status_code >= 100 AND status_code < 600)
) PARTITION BY RANGE (timestamp);

CREATE TABLE api_logs_default PARTITION OF api_logs DEFAULT;

CREATE INDEX idx_api_logs_user_date ON api_logs(user_id,  timestamp DESC);
CREATE INDEX idx_api_logs_api_date  ON api_logs(api_id,   timestamp DESC);
CREATE INDEX idx_api_logs_timestamp ON api_logs(timestamp DESC);
CREATE INDEX idx_api_logs_status    ON api_logs(status_code);
CREATE INDEX idx_api_logs_errors    ON api_logs(timestamp DESC) WHERE status_code >= 400;

-- ============================================================
-- TABLE METADATA CACHE
-- Populated by driver get_columns() calls; refreshed on demand.
-- ============================================================
CREATE TABLE table_metadata_cache (
    id            SERIAL PRIMARY KEY,
    connection_id INTEGER NOT NULL REFERENCES user_database_connections(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    schema_name   VARCHAR(255) NOT NULL,
    table_name    VARCHAR(255) NOT NULL,
    column_count  INTEGER,
    row_count     BIGINT,
    size_bytes    BIGINT,
    size_formatted VARCHAR(50),
    index_count   INTEGER,
    fk_count      INTEGER,
    primary_key   TEXT[],
    columns       JSONB,
    indexes       JSONB,
    foreign_keys  JSONB,
    scanned_at    TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    created_at    TIMESTAMP WITH TIME ZONE DEFAULT NOW(),

    CONSTRAINT unique_table_per_connection UNIQUE(connection_id, schema_name, table_name)
);

CREATE INDEX idx_metadata_cache_connection ON table_metadata_cache(connection_id);
CREATE INDEX idx_metadata_cache_user       ON table_metadata_cache(user_id);

-- ============================================================
-- RATE LIMIT ATTEMPTS  (migration 010)
-- Append-only; pruned hourly by app/main.py session_cleanup_loop.
-- Replaces in-process per-worker dicts so the limit is accurate
-- across multiple uvicorn workers.
-- ============================================================
CREATE TABLE rate_limit_attempts (
    id           BIGSERIAL PRIMARY KEY,
    key          VARCHAR(255)             NOT NULL,   -- e.g. "login:1.2.3.4"
    attempted_at TIMESTAMPTZ              NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_rla_key_time ON rate_limit_attempts (key, attempted_at);

-- ============================================================
-- SCHEDULED JOBS  (migration 011 + 012 — final state)
-- The user-facing scheduler: pick an API, set a refresh interval,
-- results are pre-computed into Redis snapshot cache so subsequent
-- requests serve from cache instead of hitting the user's DB.
-- 012 dropped the original webhook-delivery columns (destination_url,
-- format, cron_expression) and replaced cron with a simple seconds
-- interval.
-- ============================================================
CREATE TABLE scheduled_jobs (
    id                       SERIAL PRIMARY KEY,
    user_id                  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    api_id                   INTEGER NOT NULL REFERENCES generated_apis(id) ON DELETE CASCADE,
    name                     VARCHAR(255) NOT NULL,
    refresh_interval_seconds INTEGER NOT NULL DEFAULT 3600,
    interval_label           VARCHAR(50) NOT NULL DEFAULT 'Every 1 hour',
    is_active                BOOLEAN NOT NULL DEFAULT true,
    last_run_at              TIMESTAMPTZ,
    next_run_at              TIMESTAMPTZ,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_scheduled_jobs_user ON scheduled_jobs (user_id);
CREATE INDEX idx_scheduled_jobs_api  ON scheduled_jobs (api_id);
CREATE INDEX idx_scheduled_jobs_next ON scheduled_jobs (next_run_at) WHERE is_active = true;

CREATE TABLE scheduled_job_runs (
    id              BIGSERIAL PRIMARY KEY,
    job_id          INTEGER NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at    TIMESTAMPTZ,
    status          VARCHAR(20) NOT NULL DEFAULT 'running' CHECK (status IN ('running','success','failed')),
    rows_returned   INTEGER,
    duration_ms     INTEGER,
    error_message   TEXT
);

CREATE INDEX idx_job_runs_job_id ON scheduled_job_runs (job_id, started_at DESC);

-- ============================================================
-- TRIGGERS  (auto-update updated_at)
-- ============================================================
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER update_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER update_connections_updated_at
    BEFORE UPDATE ON user_database_connections
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER update_generated_apis_updated_at
    BEFORE UPDATE ON generated_apis
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- ============================================================
-- INITIAL DATA
-- Default admin account — change password immediately in production
-- Password: Test123456
-- ============================================================
INSERT INTO users (username, password_hash, email, is_admin, email_verified)
VALUES (
    'admin',
    '$pbkdf2-sha256$29000$gjAmxJgT4lyLMaaU8n4vRQ$NwnU5/2OwilfGYCnwe7MQz119B2Cbs7UDFli3Z.1kWc',
    'admin@orbixapi.com',
    TRUE,
    TRUE
) ON CONFLICT (username) DO NOTHING;

-- ============================================================
-- ROW-LEVEL SECURITY  (migration 015)
-- ============================================================
-- The table owner (whoever runs this file) keeps implicit BYPASSRLS so
-- the app keeps working unchanged. Real enforcement activates when the
-- app's connection string switches to the no-bypass `orbix_app` role —
-- see tasks/RLS_ROLLOUT.md for the operator runbook.
--
-- After running schema.sql on a fresh install, an operator should:
--   1. ALTER ROLE orbix_app WITH LOGIN PASSWORD '<random>';
--   2. Set PLATFORM_DB_APP_USER + PLATFORM_DB_APP_PASSWORD env vars.
-- Until step 2, the app falls back to the bypass user — no behavior change.

-- ─── orbix_app role ─────────────────────────────────────────
-- NOLOGIN until step 1 above. Never owns any tables, so RLS policies
-- always apply when it queries.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'orbix_app') THEN
        CREATE ROLE orbix_app NOLOGIN;
    END IF;
END$$;

-- ─── Grants ─────────────────────────────────────────────────
DO $$
BEGIN
    EXECUTE 'GRANT CONNECT ON DATABASE ' || quote_ident(current_database()) || ' TO orbix_app';
END$$;
GRANT USAGE  ON SCHEMA public TO orbix_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO orbix_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO orbix_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO orbix_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO orbix_app;

-- ─── Helper: extract current request's user_id ──────────────
-- NULLIF guard so empty / unset returns NULL instead of crashing the int cast.
CREATE OR REPLACE FUNCTION app_current_user_id() RETURNS integer
    LANGUAGE sql STABLE
    AS $$
    SELECT NULLIF(current_setting('app.user_id', true), '')::int
$$;
GRANT EXECUTE ON FUNCTION app_current_user_id() TO orbix_app;

-- ─── ENABLE RLS + policies on every multi-tenant table ──────
-- NOT FORCE — owner keeps bypassing so migrations + admin can still work.

ALTER TABLE user_database_connections ENABLE ROW LEVEL SECURITY;
CREATE POLICY udc_user_isolation ON user_database_connections
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE password_reset_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY prt_user_isolation ON password_reset_tokens
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE email_verification_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY evt_user_isolation ON email_verification_tokens
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE user_sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY us_user_isolation ON user_sessions
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;
CREATE POLICY ak_user_isolation ON api_keys
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE generated_apis ENABLE ROW LEVEL SECURITY;
CREATE POLICY ga_user_isolation ON generated_apis
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE table_metadata_cache ENABLE ROW LEVEL SECURITY;
CREATE POLICY tmc_user_isolation ON table_metadata_cache
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE scheduled_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY sj_user_isolation ON scheduled_jobs
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

-- api_logs: SELECT strict; INSERT permits NULL user_id (pre-auth log entries).
ALTER TABLE api_logs ENABLE ROW LEVEL SECURITY;
CREATE POLICY al_select ON api_logs
    FOR SELECT TO orbix_app
    USING (user_id IS NOT NULL AND user_id = app_current_user_id());
CREATE POLICY al_insert ON api_logs
    FOR INSERT TO orbix_app
    WITH CHECK (user_id IS NULL OR user_id = app_current_user_id());
CREATE POLICY al_update ON api_logs
    FOR UPDATE TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());
CREATE POLICY al_delete ON api_logs
    FOR DELETE TO orbix_app
    USING (user_id = app_current_user_id());

-- scheduled_job_runs: no user_id column; gate via parent scheduled_jobs.
ALTER TABLE scheduled_job_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY sjr_user_isolation ON scheduled_job_runs
    FOR ALL TO orbix_app
    USING (EXISTS (
        SELECT 1 FROM scheduled_jobs
        WHERE  scheduled_jobs.id = scheduled_job_runs.job_id
        AND    scheduled_jobs.user_id = app_current_user_id()
    ))
    WITH CHECK (EXISTS (
        SELECT 1 FROM scheduled_jobs
        WHERE  scheduled_jobs.id = scheduled_job_runs.job_id
        AND    scheduled_jobs.user_id = app_current_user_id()
    ));

-- Explicitly NOT enabling RLS on:
--   users               — pre-auth lookup; app-layer authz only
--   rate_limit_attempts — per-IP key, not per-user. Cleanup uses bypass.
--   api_logs_default    — inherits parent partition's RLS (PG 11+)
