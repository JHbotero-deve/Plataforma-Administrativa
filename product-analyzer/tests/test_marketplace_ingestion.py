import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import marketplace_ingestion


class MarketplaceIngestionTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {
            "external_id": "B000000001",
            "title": "Auriculares Bluetooth",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 29.99,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "source_metadata": {"import_method": "amazon_creators_api"},
        }

    def test_discovery_stops_repeating_each_provider_after_auth_failure(self):
        calls = []

        def fail_auth(platform, query, category, limit, page=1):
            calls.append(platform)
            message = "invalid_scope" if platform == "amazon" else "InvalidAppKey"
            raise RuntimeError(message)

        with patch.object(marketplace_ingestion, "_search_candidates", side_effect=fail_auth):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=8)
        self.assertEqual(calls, ["amazon", "aliexpress"])
        self.assertEqual(len(result["amazon"]["errors"]), 1)
        self.assertEqual(len(result["aliexpress"]["errors"]), 1)
        self.assertEqual(result["amazon"]["status"], "configuration_error")
        self.assertEqual(result["aliexpress"]["status"], "configuration_error")

    def test_search_keeps_aliexpress_failure_independent_from_amazon(self):
        verified = {
            **self.candidate,
            "source_metadata": {
                "enrichment_status": "complete",
                "catalog_refresh_verified": True,
            },
        }
        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=[[self.candidate], RuntimeError("401")]),
            patch.object(marketplace_ingestion, "enrich_product", return_value=verified),
            patch.object(marketplace_ingestion, "_persist_verified", return_value=(17, 78.5, True)) as persist,
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=2)
        self.assertEqual(len(result["products"]), 1)
        self.assertTrue(result["products"][0]["verified"])
        self.assertEqual(result["products"][0]["id"], 17)
        self.assertTrue(any(error.startswith("aliexpress:") for error in result["errors"]))
        persist.assert_called_once()

    def test_automatic_discovery_deduplicates_products_across_queries(self):
        verified = {
            **self.candidate,
            "source_metadata": {
                "enrichment_status": "complete",
                "catalog_refresh_verified": True,
            },
        }
        enrich_calls = []

        def candidates(platform, query, category, limit, page=1):
            return [self.candidate] if platform == "amazon" else []

        def enrich(product, force=False):
            enrich_calls.append(dict(product))
            return verified

        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=candidates),
            patch.object(marketplace_ingestion, "enrich_product", side_effect=enrich),
            patch.object(marketplace_ingestion, "_persist_verified", return_value=(17, 78.5, True)) as persist,
            patch.object(marketplace_ingestion, "_discovery_page", return_value=7),
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=8)

        self.assertEqual(result["amazon"]["verified_and_saved"], 1)
        self.assertEqual(result["amazon"]["duplicates_skipped"], 7)
        self.assertEqual(result["aliexpress"]["verified_and_saved"], 0)
        self.assertEqual(len(enrich_calls), 1)
        self.assertEqual(enrich_calls[0]["source_metadata"]["discovery_query"], "auriculares bluetooth")
        self.assertEqual(enrich_calls[0]["source_metadata"]["discovery_page"], 7)
        persist.assert_called_once()


    def test_persistence_guard_rejects_unverified_page_before_database_access(self):
        partial = {
            **self.candidate,
            "source_metadata": {
                "enrichment_status": "partial",
                "catalog_refresh_verified": False,
            },
        }
        with patch.object(marketplace_ingestion, "get_connection") as get_connection:
            self.assertIsNone(marketplace_ingestion._persist_verified(partial, "busquedas"))
        get_connection.assert_not_called()
    def test_unverified_public_page_is_returned_but_never_persisted(self):
        partial = {
            **self.candidate,
            "source_metadata": {
                "enrichment_status": "partial",
                "catalog_refresh_verified": False,
            },
        }
        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=[[self.candidate], []]),
            patch.object(marketplace_ingestion, "enrich_product", return_value=partial),
            patch.object(marketplace_ingestion, "_persist_verified", return_value=None) as persist,
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=2)
        self.assertEqual(len(result["products"]), 1)
        self.assertFalse(result["products"][0]["verified"])
        self.assertIsNone(result["products"][0]["id"])
        persist.assert_not_called()


    def test_discovery_page_rotates_every_fifteen_minutes(self):
        first_time = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)
        next_time = first_time + timedelta(minutes=15)
        first_page = marketplace_ingestion._discovery_page(first_time)
        next_page = marketplace_ingestion._discovery_page(next_time)
        self.assertEqual(next_page, first_page % 10 + 1)

if __name__ == "__main__":
    unittest.main()
