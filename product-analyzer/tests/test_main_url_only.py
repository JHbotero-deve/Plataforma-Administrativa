import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import main
import api


class MarketplaceWorkerTests(unittest.TestCase):
    def test_radar_discovery_is_separate_from_catalog_worker(self):
        self.assertFalse(hasattr(main, "run_marketplace_ingestion"))
        self.assertTrue(callable(api.radar_cron))
        self.assertFalse(hasattr(main, "creator_configured"))
        self.assertFalse(hasattr(main, "_run_internal_high_revenue_harvest"))
        self.assertFalse(hasattr(main, "_broadcast_top_harvested_deals"))

    def test_expired_catalog_products_are_marked_stale_without_deactivation(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.rowcount = 12
        with patch.object(main, "get_connection", return_value=connection):
            main.expire_catalog()
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn("catalog_status", statements[0])
        self.assertNotIn("SET is_active = FALSE", statements[0])
        self.assertIn("UPDATE published_cards", statements[1])
        self.assertIn("price_display = 'Precio pendiente de verificación'", statements[1])
        self.assertIn("sale_price = NULL", statements[1])
        self.assertIn("profit_amount = NULL", statements[1])
        self.assertIn("opportunity_score = 0", statements[1])
        connection.commit.assert_called_once()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
