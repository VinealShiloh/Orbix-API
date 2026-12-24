-- ============================================================
-- Migration 018 — Record what the connecting role is allowed to do
-- ============================================================
-- `create_connection` only ever opened and closed a socket, so Orbix could
-- not say whether a database role held INSERT. The UI claimed a write-capable
-- role was refused; it never was. These columns store the answer read during
-- the ordinary connection test, following the `last_connection_status` /
-- `last_error_message` pattern already on this table.
--
-- Reporting only. Orbix refuses writes at the transport layer regardless of
-- what the role holds, and a write-capable role is shown, never blocked —
-- blocking would break every deployment whose role holds INSERT today.
--
-- Safe to re-run: every statement uses IF NOT EXISTS. No data is destroyed.
-- A connection tested before this migration reports NULL, which the UI shows
-- as "not checked yet" rather than as "read-only".
-- ============================================================
BEGIN;

ALTER TABLE user_database_connections
    ADD COLUMN IF NOT EXISTS role_privileges         JSONB,
    ADD COLUMN IF NOT EXISTS role_privileges_checked_at TIMESTAMP WITH TIME ZONE;

COMMENT ON COLUMN user_database_connections.role_privileges IS
    'Result of BaseDriver.get_role_privileges() from the last connection test. '
    'NULL means never checked. Reporting only — never used to refuse a connection.';

COMMIT;
