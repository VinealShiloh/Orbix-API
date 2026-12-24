-- ============================================================
-- Migration 013: Soft-delete for users
-- Keeps the record (audit trail, api_logs) but blocks all access.
-- Run ONCE against existing installations. Idempotent.
-- Fresh installs: this column is in schema.sql already.
-- ============================================================

BEGIN;

-- NULL = active account; a timestamp = soft-deleted (cannot log in / use tokens).
ALTER TABLE users ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP WITH TIME ZONE;

-- Index only the deleted rows (small) for admin/audit queries.
CREATE INDEX IF NOT EXISTS idx_users_deleted_at
    ON users (deleted_at)
    WHERE deleted_at IS NOT NULL;

COMMIT;
