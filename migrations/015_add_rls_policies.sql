-- ============================================================
-- Migration 015: Row-Level Security policies + dedicated app role
-- ============================================================
-- Background:
--   Today authorization is enforced at the app layer via WHERE user_id = <current_user>..
--   A single forgotten filter would leak data across tenants. This migration
--   adds a Postgres-level gate: RLS policies on every multi-tenant table.
--
-- How enforcement turns on:
--   * The migration owner (e.g. `postgres`) is the table OWNER and therefore
--     bypasses RLS by default — code continues to work unchanged after this
--     migration runs. No behavior change.
--   * A new role `orbix_app` is created WITHOUT BYPASSRLS. Policies apply to
--     it. Switching `PLATFORM_DB_USER` env to `orbix_app` (in a later commit)
--     is what actually flips enforcement on. Rollback = flip env back.
--
-- Pre-auth flows (login, signup, password reset, email verify, API key
-- lookup, webhook handler) continue to use the bypass role since they need
-- to query before user context is established.
--
-- Background tasks (scheduler tick, cleanup loops, partition maintenance)
-- also use the bypass role since they operate across all users.
--
-- Idempotent: every CREATE has IF NOT EXISTS or DROP IF EXISTS guard.
-- ============================================================

BEGIN;

-- ─── Role ───────────────────────────────────────────────────
-- NOLOGIN initially. Operator sets a password + LOGIN in a separate command:
--   ALTER USER orbix_app WITH LOGIN PASSWORD '...';
-- (Done out-of-band so the password never lands in git.)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'orbix_app') THEN
        CREATE ROLE orbix_app NOLOGIN;
    END IF;
END$$;

-- ─── Grants ─────────────────────────────────────────────────
-- Connect + use schema + CRUD on every existing table.
-- GRANT CONNECT uses current_database() so the migration is portable across
-- environments (the DB name differs between local, hosted and CI; CI might be
-- "postgres"). Hardcoding the name broke the original version.
-- NOTE: using quote_ident + string concat (not format with percent-I) because
-- psycopg2 scans for percent chars even on raw exec_driver_sql calls.
DO $$
BEGIN
    EXECUTE 'GRANT CONNECT ON DATABASE ' || quote_ident(current_database()) || ' TO orbix_app';
END$$;
GRANT USAGE  ON SCHEMA public TO orbix_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO orbix_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO orbix_app;

-- And on any future tables created by whoever runs this migration.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO orbix_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO orbix_app;

-- ─── Helper: extract the current request's user_id ──────────
-- Uses NULLIF so an empty string ('') also returns NULL — defensive against
-- SET LOCAL app.user_id = '' which would otherwise crash the int cast.
-- IMMUTABLE marker is a lie (it reads session state) but keeps the planner
-- happy when used in policies; the planner won't constant-fold across rows
-- because USING is evaluated per-row anyway.
CREATE OR REPLACE FUNCTION app_current_user_id() RETURNS integer
    LANGUAGE sql STABLE
    AS $$
    SELECT NULLIF(current_setting('app.user_id', true), '')::int
$$;

-- Allow orbix_app to call the helper.
GRANT EXECUTE ON FUNCTION app_current_user_id() TO orbix_app;

-- ─── RLS enable + policies (8 direct-user_id tables) ────────
-- Pattern for each table:
--   1. ALTER TABLE ENABLE ROW LEVEL SECURITY (NOT FORCE — owner still bypasses)
--   2. DROP any prior policy of same name (idempotent re-runs)
--   3. CREATE POLICY for SELECT/INSERT/UPDATE/DELETE

-- user_database_connections
ALTER TABLE user_database_connections ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS udc_user_isolation ON user_database_connections;
CREATE POLICY udc_user_isolation ON user_database_connections
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

-- password_reset_tokens
-- Note: pre-auth flow reads these by token hash before user is logged in.
-- The auth_service uses the bypass role for token lookup; this policy is
-- only relevant if orbix_app ever queries these directly (post-login token
-- introspection, e.g., revoke-other-tokens UI).
-- Guarded 2026-12-18: migration 019 dropped this table, so on a fresh install
-- it may never exist. A migration that touches an object a later migration
-- removes must be able to run anyway, or no new install can ever boot.
DO $$
BEGIN
    IF to_regclass('public.password_reset_tokens') IS NOT NULL THEN
        ALTER TABLE password_reset_tokens ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS prt_user_isolation ON password_reset_tokens;
        CREATE POLICY prt_user_isolation ON password_reset_tokens
            FOR ALL TO orbix_app
            USING      (user_id = app_current_user_id())
            WITH CHECK (user_id = app_current_user_id());
    END IF;
END $$;

-- email_verification_tokens — same pre-auth shape as password_reset_tokens
-- Guarded 2026-12-18: migration 019 dropped this table, so on a fresh install
-- it may never exist. A migration that touches an object a later migration
-- removes must be able to run anyway, or no new install can ever boot.
DO $$
BEGIN
    IF to_regclass('public.email_verification_tokens') IS NOT NULL THEN
        ALTER TABLE email_verification_tokens ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS evt_user_isolation ON email_verification_tokens;
        CREATE POLICY evt_user_isolation ON email_verification_tokens
            FOR ALL TO orbix_app
            USING      (user_id = app_current_user_id())
            WITH CHECK (user_id = app_current_user_id());
    END IF;
END $$;

-- user_sessions
-- Session validation (cookie → user) happens via the bypass role since we
-- don't know the user yet. Post-login session listing (for /settings) uses
-- this policy.
ALTER TABLE user_sessions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS us_user_isolation ON user_sessions;
CREATE POLICY us_user_isolation ON user_sessions
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

-- api_keys
-- validate_key (prefix lookup by raw key bytes) uses the bypass role —
-- pre-auth path. Post-login key listing uses this policy.
ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ak_user_isolation ON api_keys;
CREATE POLICY ak_user_isolation ON api_keys
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

-- generated_apis
-- The api_proxy resolves /api/{path} → row via bypass role (anyone can hit
-- any path; access control is via the API's own auth_type check). Dashboard
-- + generator UI use this policy.
ALTER TABLE generated_apis ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ga_user_isolation ON generated_apis;
CREATE POLICY ga_user_isolation ON generated_apis
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

-- table_metadata_cache
ALTER TABLE table_metadata_cache ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tmc_user_isolation ON table_metadata_cache;
CREATE POLICY tmc_user_isolation ON table_metadata_cache
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

-- scheduled_jobs
ALTER TABLE scheduled_jobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sj_user_isolation ON scheduled_jobs;
CREATE POLICY sj_user_isolation ON scheduled_jobs
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

-- ─── api_logs: split SELECT (strict) from INSERT (permissive) ──
-- INSERT is written from the api_proxy on every request, including
-- pre-auth failures where user_id is NULL. We use the bypass role
-- for the actual writes (see _log_request callers), so this policy
-- is really just a safety net.
ALTER TABLE api_logs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS al_select ON api_logs;
DROP POLICY IF EXISTS al_insert ON api_logs;
DROP POLICY IF EXISTS al_update ON api_logs;
DROP POLICY IF EXISTS al_delete ON api_logs;

CREATE POLICY al_select ON api_logs
    FOR SELECT TO orbix_app
    USING (user_id IS NOT NULL AND user_id = app_current_user_id());

-- INSERT permits NULL user_id (pre-auth log entries) — even though writes
-- normally go through bypass, this leaves the door open without leaking.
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

-- ─── scheduled_job_runs: gate via parent scheduled_jobs.user_id ──
-- Child table has no user_id column directly; ownership lives on the parent.
ALTER TABLE scheduled_job_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sjr_user_isolation ON scheduled_job_runs;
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

-- ─── Explicitly NOT enabling RLS on (documented for future readers) ────
-- users               — pre-auth lookup; app-layer authorization (WHERE id = :uid)
-- rate_limit_attempts — per-IP key, not per-user. Cleanup loop uses bypass.
-- api_logs_default    — inherits RLS from parent api_logs (PG11+)
--
-- New tables added later that hold per-user data MUST: (1) include user_id
-- as a column, (2) ENABLE ROW LEVEL SECURITY, (3) add a matching policy.
-- See HANDOFF §3.14 for the procedure.

COMMIT;
