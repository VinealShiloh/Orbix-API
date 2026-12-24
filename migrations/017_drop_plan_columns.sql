-- ============================================================
-- Migration 017 — Drop the pricing columns
-- ============================================================
-- Orbix stopped being a commercial product on 2026-12-10. The billing,
-- plan and licensing code is gone (app/billing/, plan_service,
-- entitlement_service, license_service, routes/billing), so nothing
-- reads these columns any more.
--
-- Safe on a fresh install too: schema.sql no longer creates them, so
-- every statement here is a no-op thanks to IF EXISTS.
--
-- Not reversible. The data is subscription state for a gateway account
-- that is no longer used.
-- ============================================================
BEGIN;

DROP INDEX IF EXISTS idx_users_plan;
DROP INDEX IF EXISTS idx_users_gateway_customer;
DROP INDEX IF EXISTS idx_users_gateway_subscription;

ALTER TABLE users
    DROP COLUMN IF EXISTS plan,
    DROP COLUMN IF EXISTS gateway_customer_id,
    DROP COLUMN IF EXISTS gateway_subscription_id,
    DROP COLUMN IF EXISTS subscription_status,
    DROP COLUMN IF EXISTS subscription_current_period_end,
    DROP COLUMN IF EXISTS subscription_cancel_at;

COMMIT;
