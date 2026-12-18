-- ============================================================
-- Migration 002: Sprint 1 — Analytics API enhancements
-- Adds is_read_only flag to generated_apis.
-- Run ONCE against existing installations.
-- Fresh installs: update schema.sql directly.
-- ============================================================

BEGIN;

-- Add read-only mode flag (default false = existing behaviour unchanged)
ALTER TABLE generated_apis
    ADD COLUMN IF NOT EXISTS is_read_only BOOLEAN NOT NULL DEFAULT FALSE;

COMMENT ON COLUMN generated_apis.is_read_only IS
    'When TRUE, POST requests to this API are rejected with 405. '
    'Use for analytics/reporting endpoints that must never mutate data.';

COMMIT;
