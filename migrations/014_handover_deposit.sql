-- MySQL 8.0.16+. Prefer app.migrate's read-only plan and explicit --apply.
-- final_price includes the deposit. Historical rows keep NULL and read as 0.
-- New approval omission or null stores 0. No historical backfill.
-- Do not run this file after app.migrate has applied the same operations.
ALTER TABLE MSP_RENTAL_HANDOVER ADD COLUMN deposit_amount INTEGER DEFAULT NULL;
ALTER TABLE MSP_RENTAL_HANDOVER ADD CONSTRAINT ck_handover_deposit
    CHECK (deposit_amount IS NULL OR (deposit_amount >= 0 AND deposit_amount <= final_price));
