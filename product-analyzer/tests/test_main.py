import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import main


class WorkerPipelineTests(unittest.TestCase):
    def test_pipeline_runs_discovery_and_notifications_after_catalog_cycle(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[], [], []]
        with (
            patch.object(main, "get_connection", return_value=connection),
            patch.object(main, "_run_marketplace_discovery") as discovery,
            patch.object(main, "expire_catalog") as expire,
            patch.object(main, "enrich_pending_products", return_value=0) as enrich,
            patch.object(main, "creator_configured", return_value=False),
            patch.object(main, "_broadcast_top_harvested_deals") as broadcast,
            patch.object(main, "_run_internal_high_revenue_harvest") as legacy_harvest,
            patch("builtins.print"),
        ):
            main.run_pipeline()
        discovery.assert_called_once()
        expire.assert_called_once()
        enrich.assert_called_once_with(connection, limit=80, max_workers=4)
        broadcast.assert_called_once_with(limit=5)
        legacy_harvest.assert_not_called()
        connection.close.assert_called_once()

    def test_telegram_failure_does_not_mark_offer_as_notified(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [{
            "id": 7,
            "title": "Producto real",
            "current_price": 20,
            "currency": "USD",
            "image_url": "https://img.example/1.jpg",
            "final_url": "https://s.click.aliexpress.com/e/example",
            "platform": "aliexpress",
            "previous_price": 40,
            "discount_pct": 50,
            "commission_rate_pct": 8,
            "sales_estimate": 300,
            "opportunity_score": 85,
        }]
        with (
            patch.object(main, "get_connection", return_value=connection),
            patch.object(main, "send_telegram_alert", side_effect=RuntimeError("Telegram unavailable")) as alert,
            patch("builtins.print"),
        ):
            main._broadcast_top_harvested_deals(limit=5)
        alert.assert_called_once()
        update_queries = [
            call for call in cursor.execute.call_args_list
            if "UPDATE products" in call.args[0]
        ]
        self.assertEqual(update_queries, [])
        connection.commit.assert_not_called()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
