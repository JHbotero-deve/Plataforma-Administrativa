import os
import unittest
from unittest.mock import patch

import init_db


class MigrationDiscoveryTests(unittest.TestCase):
    def test_migrations_are_ordered_and_include_latest_files(self):
        migrations = init_db._discover_migrations()
        versions = [migration[0] for migration in migrations]
        self.assertEqual(versions, sorted(versions))
        self.assertIn(19, versions)
        self.assertIn(23, versions)

    def test_affiliate_clicks_migration_supports_both_call_paths(self):
        migration = next(item[2] for item in init_db._discover_migrations() if item[0] == 22)
        for column in ("platform", "target_url", "user_id", "converted", "commission_earned"):
            self.assertIn(column, migration)

    def test_telegram_webhook_migration_adds_idempotency_storage(self):
        migration = next(item[2] for item in init_db._discover_migrations() if item[0] == 23)
        self.assertIn("CREATE TABLE IF NOT EXISTS telegram_webhook_updates", migration)
        self.assertIn("update_id BIGINT PRIMARY KEY", migration)
        self.assertIn("status IN ('PROCESSING', 'DONE', 'FAILED')", migration)

    def test_database_url_is_required(self):
        with patch.dict(os.environ, {"DATABASE_URL": "", "DATABASE_URL_UNPOOLED": ""}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "DATABASE_URL es obligatoria"):
                init_db._postgres_dsn()

    def test_migrations_reject_pooled_neon_endpoint(self):
        url = "postgresql://user:pass@ep-example-pooler.region.aws.neon.tech/neondb?sslmode=require"
        with patch.dict(os.environ, {"DATABASE_URL": url, "DATABASE_URL_UNPOOLED": ""}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "endpoint directo"):
                init_db._postgres_dsn()

    def test_direct_neon_endpoint_is_accepted(self):
        url = "postgresql://user:pass@ep-example.region.aws.neon.tech/neondb?sslmode=require"
        with patch.dict(os.environ, {"DATABASE_URL": url, "DATABASE_URL_UNPOOLED": ""}, clear=True):
            self.assertEqual(init_db._postgres_dsn(), url)

    def test_unpooled_neon_url_is_preferred_for_migrations(self):
        pooled = "postgresql://user:pass@ep-example-pooler.region.aws.neon.tech/neondb?sslmode=require"
        direct = "postgresql://user:pass@ep-example.region.aws.neon.tech/neondb?sslmode=require"
        with patch.dict(os.environ, {"DATABASE_URL": pooled, "DATABASE_URL_UNPOOLED": direct}, clear=True):
            self.assertEqual(init_db._postgres_dsn(), direct)


if __name__ == "__main__":
    unittest.main()
