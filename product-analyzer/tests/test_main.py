import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import main


class WorkerPipelineTests(unittest.TestCase):
    def test_pipeline_discovers_official_marketplaces_and_publishes_verified_offers(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        catalog_row = {
            "id": 9, "title": "Producto verificado", "current_price": 50,
            "previous_price": 100, "currency": "USD", "image_url": "https://images.example/product.jpg",
            "source_metadata": {}, "product_url": "https://www.amazon.com/dp/B012345678",
            "affiliate_url": None, "platform": "amazon", "category": "accesorios",
            "opportunity_score": 75,
        }
        cursor.fetchall.side_effect = [
            [catalog_row],
            [{"category": "accesorios", "currency": "USD", "avg_price": 30}],
            [{"id": 7}],
        ]
        cursor.fetchone.return_value = {"category": "accesorios", "currency": "USD"}
        discovery = {
            "amazon": {"received": 3, "verified_and_saved": 2, "status": "ok"},
            "aliexpress": {"received": 4, "verified_and_saved": 3, "status": "ok"},
        }
        with (
            patch.object(main, "init_database") as initialize,
            patch.object(main, "ensure_storefront_section_storage") as ensure_sections,
            patch.object(main, "run_marketplace_ingestion", return_value=discovery) as discover,
            patch.object(main, "get_connection", return_value=connection),
            patch.object(main, "expire_catalog") as expire,
            patch.object(main, "enrich_pending_products", return_value=5) as enrich,
            patch.object(main, "publish_catalog_product", return_value={"sale_price": 50}) as publish,
            patch.object(main, "score_product", return_value=80) as score,
            patch.object(main, "_broadcast_top_verified_offers") as broadcast,
            patch("builtins.print"),
        ):
            result = main.run_pipeline()
        initialize.assert_called_once_with()
        ensure_sections.assert_called_once_with()
        discover.assert_called_once_with(target_per_platform=8)
        expire.assert_called_once_with(connection)
        enrich.assert_called_once_with(connection, limit=80, max_workers=4)
        publish.assert_called_once_with(connection, 9, catalog_row, 75, commit=False)
        self.assertEqual(result["published"], 1)
        score.assert_called_once_with(connection, 7, 30.0)
        broadcast.assert_called_once_with(limit=os.getenv("CENTRAL_TELEGRAM_PER_SECTION", "1"))
        connection.close.assert_called_once()
        sql = " ".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("p.previous_price", sql)
        self.assertIn("c.name AS category", sql)
        self.assertIn("LEFT JOIN categories c ON c.id = p.category_id", sql)
        self.assertIn("LOWER(pl.name) IN ('amazon', 'aliexpress')", sql)

    def test_pipeline_continues_when_a_provider_discovery_fails(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[], [], []]
        with (
            patch.object(main, "init_database") as initialize,
            patch.object(main, "ensure_storefront_section_storage"),
            patch.object(main, "run_marketplace_ingestion", side_effect=RuntimeError("API unavailable")),
            patch.object(main, "get_connection", return_value=connection),
            patch.object(main, "expire_catalog"),
            patch.object(main, "enrich_pending_products", return_value=0),
            patch.object(main, "publish_catalog_product", return_value=None),
            patch.object(main, "score_product"),
            patch.object(main, "_broadcast_top_verified_offers"),
            patch("builtins.print"),
        ):
            main.run_pipeline()
        initialize.assert_called_once_with()
        connection.close.assert_called_once()

    def test_telegram_broadcast_is_per_section_and_only_marks_confirmed_deliveries(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [
            [{"id": 11, "title": "Portátil", "current_price": 500, "previous_price": 1000, "currency": "USD", "image_url": "https://images.example/portatil.jpg", "final_url": "https://amazon.com/dp/B000000011", "platform": "amazon", "category": "tecnologia", "opportunity_score": 80}],
            [{"id": 12, "title": "Taladro", "current_price": 90, "previous_price": 180, "currency": "USD", "image_url": "https://images.example/taladro.jpg", "final_url": "https://amazon.com/dp/B000000012", "platform": "amazon", "category": "ferreteria", "opportunity_score": 75}],
        ]
        sections = [
            {"slug": "tecnologia", "title": "Tecnología", "category_names": ["tecnologia"]},
            {"slug": "ferreteria", "title": "Ferretería", "category_names": ["ferreteria"]},
        ]
        with (
            patch.object(main, "get_storefront_sections", return_value=sections),
            patch.object(main, "get_connection", return_value=connection),
            patch.object(main, "send_telegram_alert", side_effect=[True, False]) as send,
            patch.object(main.time, "sleep"),
        ):
            result = main._broadcast_top_verified_offers(limit=1)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["sections"]["tecnologia"]["sent"], 1)
        self.assertEqual(result["sections"]["ferreteria"]["sent"], 0)
        self.assertEqual(send.call_args_list[0].args[0]["section_title"], "Tecnología")
        updates = [call for call in cursor.execute.call_args_list if "UPDATE products" in call.args[0]]
        self.assertEqual(len(updates), 1)
        self.assertIn("telegram_sections_notified", updates[0].args[0])
        self.assertEqual(updates[0].args[1], ("tecnologia", 11))


if __name__ == "__main__":
    unittest.main()
