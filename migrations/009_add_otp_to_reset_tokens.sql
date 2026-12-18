-- ============================================================
-- Migration 009 — Add OTP code column to password_reset_tokens
--
-- Stores a 6-digit numeric code alongside the full reset token
-- so users can enter it manually if the email link is broken.
-- ============================================================

ALTER TABLE password_reset_tokens
    ADD COLUMN IF NOT EXISTS otp_code VARCHAR(6);
