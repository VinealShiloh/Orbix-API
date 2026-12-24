-- ============================================================
-- Migration 007 — API Deprecation
--
-- Adds `deprecated_at` to generated_apis so older versions of
-- an API can be marked deprecated without being deleted.
--
-- Deprecated APIs:
--   - Continue to serve traffic (is_active remains true)
--   - Return X-API-Deprecated: true + Sunset header on each response
--   - Show an amber "Deprecated" badge in the generator list
--
-- Auto-deprecation: when a new version (v2, v3, ...) is published
-- for the same user+connection+schema+table, previous versions
-- have deprecated_at set automatically.
-- ============================================================

ALTER TABLE generated_apis
    ADD COLUMN IF NOT EXISTS deprecated_at TIMESTAMP WITH TIME ZONE;

CREATE INDEX IF NOT EXISTS idx_generated_apis_deprecated
    ON generated_apis(user_id, deprecated_at)
    WHERE deprecated_at IS NOT NULL;
