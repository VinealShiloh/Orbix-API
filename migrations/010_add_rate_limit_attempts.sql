-- ============================================================
-- Migration 010 — Rate limit attempts table
--
-- Replaces in-process Python dicts (_login_attempts, _fp_attempts)
-- which were broken under multi-worker deployments (each worker kept
-- its own independent counter so the effective limit was limit × workers).
--
-- This table is append-only during normal operation; old rows are pruned
-- by the hourly session cleanup loop in main.py.
-- ============================================================

CREATE TABLE IF NOT EXISTS rate_limit_attempts (
    id           BIGSERIAL PRIMARY KEY,
    key          VARCHAR(255)             NOT NULL,   -- e.g. "login:1.2.3.4"
    attempted_at TIMESTAMPTZ              NOT NULL DEFAULT NOW()
);

-- Covering index: filters by key then prunes/counts by time
CREATE INDEX IF NOT EXISTS idx_rla_key_time
    ON rate_limit_attempts (key, attempted_at);
