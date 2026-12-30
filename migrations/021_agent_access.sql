-- ============================================================
-- Migration 021 — Agent access
-- ============================================================
-- An agent key is NOT an API key. It lives in its own table so that neither
-- can ever be accepted where the other is expected: the REST proxy looks only
-- in api_keys, and /mcp looks only here.
--
-- connection_ids is the whole boundary on what an agent can read. It is a
-- plain array rather than a join table: ids come from a sequence and are never
-- reused, so an id left behind by a deleted connection matches nothing.
--
-- Safe to re-run.
-- ============================================================
BEGIN;

CREATE TABLE IF NOT EXISTS agent_keys (
    id             SERIAL PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name           VARCHAR(100) NOT NULL,
    key_hash       VARCHAR(64) UNIQUE NOT NULL,
    key_prefix     VARCHAR(20) NOT NULL,
    connection_ids INTEGER[] NOT NULL,
    expires_at     TIMESTAMPTZ NOT NULL,
    last_used_at   TIMESTAMPTZ,
    revoked_at     TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agent_keys_user ON agent_keys(user_id);

CREATE TABLE IF NOT EXISTS agent_activity (
    id           BIGSERIAL PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agent_key_id INTEGER NOT NULL REFERENCES agent_keys(id) ON DELETE CASCADE,
    tool         VARCHAR(50) NOT NULL,
    target       TEXT,
    ok           BOOLEAN NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agent_activity_user
    ON agent_activity(user_id, created_at DESC);

ALTER TABLE generated_apis ADD COLUMN IF NOT EXISTS created_by_agent VARCHAR(100);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_keys, agent_activity TO orbix_app;
GRANT USAGE, SELECT ON agent_keys_id_seq, agent_activity_id_seq TO orbix_app;

ALTER TABLE agent_keys ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS agk_user_isolation ON agent_keys;
CREATE POLICY agk_user_isolation ON agent_keys
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

ALTER TABLE agent_activity ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS aga_user_isolation ON agent_activity;
CREATE POLICY aga_user_isolation ON agent_activity
    FOR ALL TO orbix_app
    USING      (user_id = app_current_user_id())
    WITH CHECK (user_id = app_current_user_id());

COMMIT;
