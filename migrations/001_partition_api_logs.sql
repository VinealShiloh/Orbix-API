-- ============================================================
-- Migration 001: Convert api_logs to monthly partitioned table
-- ============================================================
--
-- Strategy:
--   1. Rename existing table to api_logs_legacy
--   2. Create new partitioned api_logs (same columns)
--   3. Create current + next 2 month partitions
--   4. Copy data from legacy into new table
--   5. Drop legacy table
--
-- Idempotent: the whole body is skipped when api_logs is already a
-- partitioned table — which is the case on a fresh install (schema.sql
-- creates it partitioned) and on any DB where this migration already
-- ran. Every other migration in this directory is guarded the same way
-- (IF NOT EXISTS / CREATE OR REPLACE / DROP IF EXISTS), so the runner
-- can safely re-run the full set against any schema rather than
-- guessing which ones a pre-existing DB is already at.
--
-- Atomic: a DO block is a single statement, so a failure part-way
-- rolls the whole thing back.
-- Expected duration: seconds on small datasets, minutes on millions of rows.
-- ============================================================

DO $migration$
DECLARE
    m DATE;
    partition_name TEXT;
    start_bound TEXT;
    end_bound TEXT;
BEGIN
    -- ─── Guard ──────────────────────────────────────────────
    -- relkind 'p' = partitioned table. Already done: nothing to do.
    IF EXISTS (
        SELECT 1 FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = 'api_logs'
          AND c.relkind = 'p'
    ) THEN
        RAISE NOTICE 'api_logs is already partitioned — skipping migration 001';
        RETURN;
    END IF;

    -- Step 1: Rename existing plain table
    ALTER TABLE api_logs RENAME TO api_logs_legacy;

    -- Step 2: Create partitioned table
    CREATE TABLE api_logs (
        id BIGSERIAL,

        user_id    INTEGER REFERENCES users(id)    ON DELETE SET NULL,
        api_key_id INTEGER REFERENCES api_keys(id) ON DELETE SET NULL,

        -- api_id: soft reference only (no FK on partitioned table — see schema.sql comment)
        api_id INTEGER,

        method       VARCHAR(10) NOT NULL,
        path         TEXT        NOT NULL,
        query_params JSONB,
        request_body JSONB,

        status_code         INTEGER NOT NULL,
        response_time_ms    INTEGER,
        response_size_bytes INTEGER,
        error_message       TEXT,

        ip_address INET,
        user_agent TEXT,

        timestamp TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,

        PRIMARY KEY (id, timestamp),
        CONSTRAINT valid_http_method CHECK (
            method IN ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'HEAD')
        ),
        CONSTRAINT valid_status_code CHECK (status_code >= 100 AND status_code < 600)
    ) PARTITION BY RANGE (timestamp);

    -- Default partition catches rows outside named monthly partitions
    CREATE TABLE api_logs_default PARTITION OF api_logs DEFAULT;

    -- Indexes (propagate to all partitions automatically)
    CREATE INDEX idx_api_logs_user_date  ON api_logs(user_id,   timestamp DESC);
    CREATE INDEX idx_api_logs_api_date   ON api_logs(api_id,    timestamp DESC);
    CREATE INDEX idx_api_logs_timestamp  ON api_logs(timestamp DESC);
    CREATE INDEX idx_api_logs_status     ON api_logs(status_code);
    CREATE INDEX idx_api_logs_method     ON api_logs(method);
    CREATE INDEX idx_api_logs_errors     ON api_logs(timestamp DESC) WHERE status_code >= 400;

    -- Step 3: Create monthly partitions for the last 3 months + next 2 months
    FOR i IN -3..2 LOOP
        m := DATE_TRUNC('month', NOW()) + (i || ' months')::INTERVAL;
        partition_name := 'api_logs_' || TO_CHAR(m, 'YYYY_MM');
        start_bound    := TO_CHAR(m, 'YYYY-MM-DD');
        end_bound      := TO_CHAR(m + '1 month'::INTERVAL, 'YYYY-MM-DD');

        IF NOT EXISTS (
            SELECT 1 FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = partition_name
        ) THEN
            EXECUTE format(
                'CREATE TABLE %I PARTITION OF api_logs FOR VALUES FROM (%L) TO (%L)',
                partition_name, start_bound, end_bound
            );
            RAISE NOTICE 'Created partition % (% → %)', partition_name, start_bound, end_bound;
        END IF;
    END LOOP;

    -- Step 4: Copy existing data into the partitioned table
    -- Rows with NULL timestamp go to api_logs_default
    INSERT INTO api_logs (
        id, user_id, api_key_id, api_id, method, path,
        query_params, request_body, status_code, response_time_ms,
        response_size_bytes, error_message, ip_address, user_agent, timestamp
    )
    SELECT
        id, user_id, api_key_id, api_id, method, path,
        query_params, request_body, status_code, response_time_ms,
        response_size_bytes, error_message, ip_address, user_agent,
        COALESCE(timestamp, NOW())  -- handle any legacy NULLs
    FROM api_logs_legacy;

    -- Step 5: Drop legacy table (data is now in the partitioned table)
    DROP TABLE api_logs_legacy;

    -- Resync the id sequence so new rows don't collide with copied rows
    PERFORM setval(
        pg_get_serial_sequence('api_logs_default', 'id'),
        COALESCE((SELECT MAX(id) FROM api_logs), 1)
    );
END
$migration$;
