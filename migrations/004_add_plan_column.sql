-- ============================================================
-- Migration 004 — Add plan column to users
-- Run on existing installs:
--   psql $DATABASE_URL -f migrations/004_add_plan_column.sql
-- Applied automatically at boot; see migrations/MIGRATIONS.md
-- ============================================================

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS plan VARCHAR(20) NOT NULL DEFAULT 'free';

CREATE INDEX IF NOT EXISTS idx_users_plan ON users(plan);
