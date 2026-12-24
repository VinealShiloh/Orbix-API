-- Migration 012: Rebuild Scheduler for Redis Snapshot Cache
-- Drops webhook-delivery columns, adds refresh_interval_seconds.
-- Existing jobs are preserved; destination_url/format are removed.

-- Drop old columns (webhook model)
ALTER TABLE scheduled_jobs DROP COLUMN IF EXISTS destination_url;
ALTER TABLE scheduled_jobs DROP COLUMN IF EXISTS format;
ALTER TABLE scheduled_jobs DROP COLUMN IF EXISTS cron_expression;

-- Add simple interval column (seconds)
ALTER TABLE scheduled_jobs ADD COLUMN IF NOT EXISTS
    refresh_interval_seconds INTEGER NOT NULL DEFAULT 3600;

-- Re-label: next_run_at stays, last_run_at stays
-- Add human-readable label for interval (e.g. "Every 1 hour")
ALTER TABLE scheduled_jobs ADD COLUMN IF NOT EXISTS
    interval_label VARCHAR(50) NOT NULL DEFAULT 'Every 1 hour';

-- scheduled_job_runs: drop http_status (no longer POSTing anywhere)
ALTER TABLE scheduled_job_runs DROP COLUMN IF EXISTS http_status;
ALTER TABLE scheduled_job_runs DROP COLUMN IF EXISTS error_message;
ALTER TABLE scheduled_job_runs ADD COLUMN IF NOT EXISTS
    error_message TEXT;

-- Recreate partial index for due-jobs query
DROP INDEX IF EXISTS idx_scheduled_jobs_next;
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_next
    ON scheduled_jobs (next_run_at) WHERE is_active = true;
