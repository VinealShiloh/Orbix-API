-- ============================================================
-- Migration 006: Billing / Payment Gateway columns
-- Gateway-agnostic — works with Stripe, LemonSqueezy, Razorpay, Paddle.
-- Run ONCE against existing installations.
-- Fresh installs: these columns are in schema.sql already.
-- ============================================================

BEGIN;

-- IDs from whichever payment gateway is active
ALTER TABLE users ADD COLUMN IF NOT EXISTS gateway_customer_id VARCHAR(255);
ALTER TABLE users ADD COLUMN IF NOT EXISTS gateway_subscription_id VARCHAR(255);

-- Subscription lifecycle
ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_status VARCHAR(50) DEFAULT 'none';
    -- values: none | trialing | active | past_due | paused | cancelled | expired

ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_current_period_end TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_cancel_at TIMESTAMP;

-- Indexes for webhook lookups (gateway fires with customer/subscription ID)
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_gateway_customer
    ON users (gateway_customer_id)
    WHERE gateway_customer_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_gateway_subscription
    ON users (gateway_subscription_id)
    WHERE gateway_subscription_id IS NOT NULL;

COMMIT;
