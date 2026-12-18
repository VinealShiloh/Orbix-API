-- ============================================================
-- Migration 009 — Add OTP code column to password_reset_tokens
--
-- Stores a 6-digit numeric code alongside the full reset token
-- so users can enter it manually if the email link is broken.
-- ============================================================

-- Guarded 2026-12-18: migration 019 dropped this table, so on a fresh install
-- it may never exist. A migration that touches an object a later migration
-- removes must be able to run anyway, or no new install can ever boot.
DO $$
BEGIN
    IF to_regclass('public.password_reset_tokens') IS NOT NULL THEN
        ALTER TABLE password_reset_tokens
            ADD COLUMN IF NOT EXISTS otp_code VARCHAR(6);
    END IF;
END $$;
