import sys
import unittest
from pathlib import Path
from unittest.mock import patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import marketplace_ingestion


class MarketplaceIngestionTests(unittest.TestCase):
    def test_discovery_limit_never_drops_below_50_per_store(self):
        self.assertEqual(marketplace_ingestion._limit(3), 50)
        self.assertEqual(marketplace_ingestion._limit(50), 50)
        self.assertEqual(marketplace_ingestion._limit(150), 100)

    def setUp(self):
        self.candidate = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Auriculares Bluetooth",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 29.99,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "category": "tecnologia",
            "source_metadata": {
                "field_sources": {
                    "title": "public_product_page",
                    "price": "public_product_page",
                    "currency": "public_product_page",
                    "image_url": "public_product_page",
                    "category": "public_product_page",
                },
                "enrichment_status": "complete",
            },
        }

    def test_discovery_stores_partial_and_verified_products_outside_neon(self):
        stored = [{**self.candidate, "status": "verified", "missing_fields": []}]
        def search_candidates(platform, query, category, limit):
            return [self.candidate] if platform == "amazon" else []

        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=search_candidates) as search,
            patch.object(marketplace_ingestion, "enrich_product", return_value=self.candidate),
            patch.object(marketplace_ingestion, "save_products", return_value=stored) as save,
            patch("radar_store.save_run_state"),
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=5, categories=["tecnologia"])
        self.assertEqual(search.call_count, 2)
        self.assertTrue(all(call.args[2] == "tecnologia" for call in search.call_args_list))
        self.assertTrue(all(call.args[3] == 50 for call in search.call_args_list))
        self.assertEqual(result["amazon"]["received"], 1)
        self.assertEqual(result["amazon"]["saved_to_radar"], 1)
        self.assertEqual(result["amazon"]["verified_and_saved"], 1)
        self.assertEqual(result["aliexpress"]["status"], "empty")
        save.assert_called_once()
        self.assertEqual(save.call_args.args[0][0]["product_url"], self.candidate["product_url"])

    def test_provider_failures_are_reported_and_do_not_stop_the_other_store(self):
        calls = []

        def fail_amazon(platform, query, category, limit):
            calls.append(platform)
            if platform == "amazon":
                raise RuntimeError("HTTP 403")
            return []

        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=fail_amazon),
            patch.object(marketplace_ingestion, "save_products", return_value=[]),
            patch("radar_store.save_run_state") as save_state,
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=5, categories=["tecnologia"])
        self.assertEqual(set(calls), {"amazon", "aliexpress"})
        self.assertEqual(result["amazon"]["status"], "error")
        self.assertIn("HTTP 403", result["amazon"]["errors"][0])
        self.assertEqual(result["aliexpress"]["status"], "empty")
        save_state.assert_called_once()

    def test_empty_discovery_is_recorded_in_radar_state(self):
        with (
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[]),
            patch.object(marketplace_ingestion, "save_products", return_value=[]),
            patch("radar_store.save_run_state") as save_state,
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=5, categories=["tecnologia"])
        self.assertEqual(result["amazon"]["status"], "empty")
        self.assertEqual(result["aliexpress"]["status"], "empty")
        save_state.assert_called_once()
        self.assertEqual(save_state.call_args.args[0]["status"], "empty")

    def test_search_import_uses_both_platforms_and_persists_candidates(self):
        verified = {**self.candidate, "source_metadata": self.candidate["source_metadata"]}
        stored = [{**verified, "status": "verified"}]
        def search_candidates(platform, query, category, limit):
            return [self.candidate] if platform == "amazon" else []

        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=search_candidates) as search,
            patch.object(marketplace_ingestion, "enrich_product", return_value=verified),
            patch.object(marketplace_ingestion, "save_products", return_value=stored) as save,
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=8, category="tecnologia")
        self.assertEqual(search.call_count, 2)
        self.assertTrue(all(call.args[3] == 50 for call in search.call_args_list))
        self.assertEqual(result["found"], 1)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["products"][0]["status"], "verified")
        save.assert_called_once()

    def test_search_reports_provider_error_without_fake_search_fallback(self):
        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=RuntimeError("HTTP 403")),
            patch.object(marketplace_ingestion, "save_products", return_value=[]) as save,
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=8, category="tecnologia")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["found"], 0)
        self.assertTrue(result["errors"])
        save.assert_called_once()
        self.assertEqual(save.call_args.args[0], [])

    def test_empty_search_is_persisted_as_a_run_without_fake_products(self):
        with (
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[]),
            patch.object(marketplace_ingestion, "save_products", return_value=[]) as save,
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=4, category="accesorios")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["found"], 0)
        save.assert_called_once()
        self.assertEqual(save.call_args.args[0], [])
        self.assertEqual(save.call_args.args[1]["status"], "empty")

    def test_default_automatic_discovery_rotates_one_category_per_two_hour_slot(self):
        with (
            patch.dict("os.environ", {"CENTRAL_INGESTION_ROTATION": "slot"}, clear=True),
            patch.object(marketplace_ingestion.time, "time", return_value=7200 * 3),
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[]) as search,
            patch.object(marketplace_ingestion, "save_products", return_value=[]),
            patch("radar_store.save_run_state"),
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=5)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(result["amazon"]["status"], "empty")
        self.assertEqual(result["aliexpress"]["status"], "empty")
        self.assertEqual(search.call_args_list[0].args[2], marketplace_ingestion.DISCOVERY_QUERIES[3][0])


if __name__ == "__main__":
    unittest.main()
