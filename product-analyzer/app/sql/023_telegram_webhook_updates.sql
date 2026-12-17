CREATE TABLE IF NOT EXISTS telegram_webhook_updates (
    update_id BIGINT PRIMARY KEY,
    status VARCHAR(20) NOT NULL DEFAULT 'PROCESSING'
        CHECK (status IN ('PROCESSING', 'DONE', 'FAILED')),
    attempts INTEGER NOT NULL DEFAULT 1,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ,
    last_error VARCHAR(120)
);

CREATE INDEX IF NOT EXISTS idx_telegram_webhook_updates_status_received
ON telegram_webhook_updates(status, received_at);
