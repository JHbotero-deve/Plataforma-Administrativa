import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import marketplace_ingestion
import discount_harvester


class MarketplaceIngestionTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {
            "external_id": "B000000001",
            "title": "Auriculares Bluetooth",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 29.99,
            "previous_price": 59.99,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "source_metadata": {"import_method": "amazon_creators_api"},
        }

    def test_discovery_stops_repeating_each_provider_after_auth_failure(self):
        calls = []

        def fail_auth(platform, query, category, limit):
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
            patch.object(marketplace_ingestion, "_persist_verified", return_value=(17, 78.5)) as persist,
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=2)
        self.assertEqual(len(result["products"]), 1)
        self.assertTrue(result["products"][0]["verified"])
        self.assertEqual(result["products"][0]["id"], 17)
        self.assertTrue(any(error.startswith("aliexpress:") for error in result["errors"]))
        persist.assert_called_once()

    def test_verified_forty_percent_offer_is_published_after_persistence(self):
        product = {
            **self.candidate,
            "platform": "amazon",
            "source_metadata": {"catalog_refresh_verified": True, "enrichment_status": "complete", "field_sources": {"title": "public_product_page", "price": "public_product_page", "currency": "public_product_page", "image_url": "public_product_page"}},
        }
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value.fetchone.return_value = {"average": 29.99}
        with (
            patch.object(marketplace_ingestion, "get_connection", return_value=connection),
            patch.object(marketplace_ingestion, "upsert_product", return_value=17),
            patch.object(marketplace_ingestion, "score_product", return_value=75),
            patch.object(marketplace_ingestion, "publish_discounted_offer", return_value={"discount_pct": 50}) as publish,
        ):
            self.assertEqual(marketplace_ingestion._persist_verified(product, "tecnologia"), (17, 75))
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[1], 17)

    def test_legacy_harvester_delegates_to_verified_official_ingestion(self):
        result = {"amazon": {"received": 4, "verified_and_saved": 2}, "aliexpress": {"received": 3, "verified_and_saved": 1}}
        with patch.object(marketplace_ingestion, "run_marketplace_ingestion", return_value=result) as run:
            summary = discount_harvester.harvest_discounted_products(6)
        run.assert_called_once_with(target_per_platform=6, min_discount_pct=40)
        self.assertEqual(summary["amazon"]["published"], 2)
        self.assertEqual(summary["aliexpress"]["injected"], 1)

    def test_persistence_rejects_verified_product_below_40_percent_discount(self):
        product = {
            **self.candidate,
            "previous_price": 35.0,
            "source_metadata": {"catalog_refresh_verified": True, "enrichment_status": "complete", "field_sources": {"title": "public_product_page", "price": "public_product_page", "currency": "public_product_page", "image_url": "public_product_page"}},
        }
        with patch.object(marketplace_ingestion, "get_connection") as get_connection:
            self.assertIsNone(marketplace_ingestion._persist_verified(product, "tecnologia", min_discount_pct=40))
        get_connection.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()
