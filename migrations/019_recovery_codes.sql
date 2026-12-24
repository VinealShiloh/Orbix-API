-- ============================================================
-- Migration 019 — A recovery code replaces the email round-trip
-- ============================================================
-- Password reset was the only reason this edition needed an email provider,
-- an API key and a verified sending domain. Worse, email verification was
-- enforced on every account with no opt-out, so a self-host with no provider
-- configured could create an account and then never log into it. The only way
-- through was a development-mode fallback that printed the link in the page.
-- See ISSUES.md, 2026-12-18.
--
-- A recovery code is generated at signup, shown once, and stored only as a
-- pbkdf2_sha256 hash — the same hasher as passwords — so a database dump does
-- not yield it. Using it sets a new password and issues a replacement.
--
-- DESTRUCTIVE. Three objects are dropped because nothing reads them after this
-- change: the email_verified gate and both token tables. Their RLS policies go
-- with them via CASCADE. Dropped columns cannot be restored; back up first if
-- this is ever run against an install whose history matters.
-- ============================================================
BEGIN;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS recovery_code_hash   VARCHAR(255),
    ADD COLUMN IF NOT EXISTS recovery_code_set_at TIMESTAMP WITH TIME ZONE;

COMMENT ON COLUMN users.recovery_code_hash IS
    'pbkdf2_sha256 hash of the single-use recovery code. NULL means the account '
    'predates recovery codes and must use `python -m app.reset_password`.';

-- The email era. Nothing reads these once the recovery code lands.
ALTER TABLE users DROP COLUMN IF EXISTS email_verified;
DROP TABLE IF EXISTS email_verification_tokens CASCADE;
DROP TABLE IF EXISTS password_reset_tokens     CASCADE;

COMMIT;
