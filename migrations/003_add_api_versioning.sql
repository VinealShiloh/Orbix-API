-- ============================================================
-- Migration 003 — API Versioning
--
-- Adds a `version` integer column to generated_apis so that
-- the same user can publish multiple versions of an API for
-- the same table (e.g. v1 = all columns, v2 = 5-column subset).
--
-- The version is also embedded in base_path:
--   /api/{username}/{table}/v{n}
--
-- This migration is safe to run against existing data:
--   - All existing rows default to version = 1
--   - Their base_paths are NOT altered (they keep the old
--     un-versioned form for backwards compatibility).
--   - New APIs created after this migration will have the
--     versioned path format automatically.
-- ============================================================

ALTER TABLE generated_apis
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;

-- Index for "get next version" query (user + connection + schema + table)
CREATE INDEX IF NOT EXISTS idx_generated_apis_version
    ON generated_apis(user_id, connection_id, schema_name, table_name);
