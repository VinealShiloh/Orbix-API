-- Migration 011: Scheduled Jobs
-- Adds scheduled_jobs and scheduled_job_runs tables for the
-- "run API on a cron, deliver results to webhook" feature (Sprint 4).

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id                  SERIAL PRIMARY KEY,
    user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    api_id              INTEGER NOT NULL REFERENCES generated_apis(id) ON DELETE CASCADE,
    name                VARCHAR(255) NOT NULL,
    cron_expression     VARCHAR(100) NOT NULL,
    destination_url     TEXT NOT NULL,
    format              VARCHAR(10) NOT NULL DEFAULT 'json' CHECK (format IN ('json','csv','parquet')),
    is_active           BOOLEAN NOT NULL DEFAULT true,
    last_run_at         TIMESTAMPTZ,
    next_run_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_user    ON scheduled_jobs (user_id);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_api     ON scheduled_jobs (api_id);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_next    ON scheduled_jobs (next_run_at) WHERE is_active = true;

CREATE TABLE IF NOT EXISTS scheduled_job_runs (
    id              BIGSERIAL PRIMARY KEY,
    job_id          INTEGER NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at    TIMESTAMPTZ,
    status          VARCHAR(20) NOT NULL DEFAULT 'running' CHECK (status IN ('running','success','failed')),
    rows_returned   INTEGER,
    duration_ms     INTEGER,
    http_status     INTEGER,
    error_message   TEXT
);

CREATE INDEX IF NOT EXISTS idx_job_runs_job_id ON scheduled_job_runs (job_id, started_at DESC);
