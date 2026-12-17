-- Unifica el esquema usado por el seguimiento de afiliados y la API.
ALTER TABLE affiliate_clicks ADD COLUMN IF NOT EXISTS platform VARCHAR(50);
ALTER TABLE affiliate_clicks ADD COLUMN IF NOT EXISTS target_url TEXT;
ALTER TABLE affiliate_clicks ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(id);
ALTER TABLE affiliate_clicks ADD COLUMN IF NOT EXISTS clicked_at TIMESTAMP NOT NULL DEFAULT NOW();
ALTER TABLE affiliate_clicks ADD COLUMN IF NOT EXISTS converted BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE affiliate_clicks ADD COLUMN IF NOT EXISTS commission_earned NUMERIC(12,2);

ALTER TABLE affiliate_clicks ALTER COLUMN platform SET DEFAULT 'unknown';
UPDATE affiliate_clicks SET platform = 'unknown' WHERE platform IS NULL;
ALTER TABLE affiliate_clicks ALTER COLUMN platform SET NOT NULL;
ALTER TABLE affiliate_clicks ALTER COLUMN target_url DROP NOT NULL;

CREATE INDEX IF NOT EXISTS idx_affiliate_clicks_product_clicked_at
ON affiliate_clicks(product_id, clicked_at DESC);
