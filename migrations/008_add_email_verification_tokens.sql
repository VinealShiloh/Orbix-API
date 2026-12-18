-- ============================================================
-- Migration 008 — Email verification tokens
--
-- Adds the email_verification_tokens table used by the
-- post-signup email verification flow.
-- ============================================================

CREATE TABLE IF NOT EXISTS email_verification_tokens (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token      VARCHAR(255) UNIQUE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at    TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_email_verify_token  ON email_verification_tokens(token)      WHERE used_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_email_verify_user   ON email_verification_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_email_verify_expiry ON email_verification_tokens(expires_at) WHERE used_at IS NULL;
