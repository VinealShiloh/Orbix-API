-- ============================================================
-- Migration 014: Column aliases for generated APIs
-- Lets users rename exposed columns at the API surface — e.g. expose
-- `unit_price` as `price`, or `order_id` as `orderId`.
-- The proxy emits `SELECT col AS alias` when an alias is present.
-- NULL / absent = no alias (column passes through unchanged).
-- Run ONCE against existing installations. Idempotent.
-- Fresh installs: this column is in schema.sql already.
-- ============================================================

BEGIN;

-- {original_column_name: alias_name, ...}
-- Empty {} or NULL = no aliases (all columns pass through).
ALTER TABLE generated_apis
    ADD COLUMN IF NOT EXISTS column_aliases JSONB;

COMMIT;
