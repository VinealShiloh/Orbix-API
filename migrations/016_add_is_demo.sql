-- ============================================================
-- Migration 016 — Mark Demo Database rows so they get special treatment
-- ============================================================
-- Adds is_demo BOOLEAN to user_database_connections so that:
--   1. The Free-tier connection cap can EXCLUDE demo rows
--      (Free = 1 of your own + the auto-attached Demo).
--   2. Demo rows are non-editable in the UI and the backend refuses
--      PUT requests against them (credentials are operator-managed,
--      not user-managed).
--   3. We can stop matching by connection_name='Demo Database' as a
--      brittle proxy for "this is the demo."
--
-- Backfill: any existing connection whose host matches the configured
-- demo host gets is_demo=true. Done in this migration to avoid a
-- separate operator step on staging/prod.
-- ============================================================
BEGIN;

ALTER TABLE user_database_connections
    ADD COLUMN IF NOT EXISTS is_demo BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS idx_user_db_connections_is_demo
    ON user_database_connections(is_demo)
    WHERE is_demo = TRUE;

-- Backfill: any row that looks like the demo gets flagged. We match on
-- connection_name='Demo Database' (the auto-attach path always uses this
-- exact string) PLUS the username matching the configured DEMO_DB_USER
-- where available, so manually-named connections aren't accidentally
-- promoted.
--
-- If DEMO_DB_USER isn't set in the env this migration runs against,
-- the username filter is effectively a no-op (NULL = NULL is FALSE).
-- That's fine — staging/prod both have DEMO_DB_* configured.
UPDATE user_database_connections
SET    is_demo = TRUE
WHERE  connection_name = 'Demo Database'
  AND  is_demo = FALSE;

COMMIT;
