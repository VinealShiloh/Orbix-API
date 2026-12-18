-- ============================================================
-- Migration 020 — One account, enforced by the database
-- ============================================================
-- PRODUCT.md says this edition is a single self-hosted account. Until now
-- that was a convention: the first signup became admin and nothing stopped a
-- second. A unique index on a constant expression is the whole enforcement —
-- every row produces the same key, so the second insert cannot land.
--
-- Partial on `deleted_at IS NULL` so a soft-deleted account does not wedge the
-- instance forever: remove the account and a new one can be created.
--
-- This also closes an enumeration hole opened by migration 019. Signup used to
-- return an identical response whether or not the email was registered, with
-- an email to the real owner as the compensating control; both went when the
-- mail provider did. With one account enforced, every signup after the first
-- is refused identically for every address, so there is nothing to probe.
-- See ISSUES.md, 2026-12-18.
--
-- Safe to re-run. Fails loudly if two accounts already exist, which is correct:
-- the operator must choose which one survives rather than have Postgres pick.
-- ============================================================
BEGIN;

CREATE UNIQUE INDEX IF NOT EXISTS one_account_only
    ON users ((true))
    WHERE deleted_at IS NULL;

COMMENT ON INDEX one_account_only IS
    'Single-account enforcement for the open-source edition. Every live row '
    'produces the same key, so a second account cannot be inserted.';

COMMIT;
