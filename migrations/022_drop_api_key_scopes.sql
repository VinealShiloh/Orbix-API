-- ============================================================
-- Migration 022 — Drop api_keys.scopes
-- ============================================================
-- Nothing ever wrote or read it. A column that looks like a permission but
-- limits nothing is worse than none.
--
-- Safe to re-run.
-- ============================================================
ALTER TABLE api_keys DROP COLUMN IF EXISTS scopes;
