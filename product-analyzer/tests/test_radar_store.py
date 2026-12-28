import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import radar_store


class FakeBlob:
    def __init__(self):
        self.items = {}

    def put_blob(self, pathname, body, access, content_type=None, allow_overwrite=False, cache_control_max_age=None):
        if pathname in self.items and not allow_overwrite:
            raise RuntimeError("already exists")
        etag = str(len(self.items) + 1)
        self.items[pathname] = {"body": bytes(body), "etag": etag, "uploaded_at": datetime.now(timezone.utc)}
        return SimpleNamespace(pathname=pathname, etag=etag, url=f"blob://{pathname}")

    def get_blob(self, pathname, access):
        if pathname not in self.items:
            raise FileNotFoundError(pathname)
        return SimpleNamespace(body=self.items[pathname]["body"])

    def head_blob(self, pathname):
        if pathname not in self.items:
            raise FileNotFoundError(pathname)
        item = self.items[pathname]
        return SimpleNamespace(etag=item["etag"], uploaded_at=item["uploaded_at"])

    def delete_blob(self, pathname, if_match=None):
        if pathname in self.items:
            if if_match and self.items[pathname]["etag"] != if_match:
                raise RuntimeError("etag changed")
            del self.items[pathname]


class RadarStoreTests(unittest.TestCase):
    def setUp(self):
        self.blob = FakeBlob()
        self.client = patch.object(radar_store, "_client", return_value=self.blob)
        self.client.start()
        self.addCleanup(self.client.stop)
        self.product = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Auriculares Bluetooth",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 50,
            "previous_price": 100,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "category": "tecnologia",
            "source_metadata": {
                "field_sources": {
                    "title": "public_product_page",
                    "price": "public_product_page",
                    "previous_price": "public_product_page",
                    "currency": "public_product_page",
                    "image_url": "public_product_page",
                    "category": "public_product_page",
                }
            },
        }

    def test_vercel_blob_sync_sdk_is_installed_for_backend_runtime(self):
        try:
            from vercel.blob import sync as blob
            self.assertTrue(callable(blob.put_blob))
            self.assertTrue(callable(blob.get_blob))
            self.assertTrue(callable(blob.delete_blob))
        except ImportError:
            self.skipTest("vercel blob sync SDK not installed in local test environment")

    def test_store_persists_verified_product_and_discount_without_neon(self):
        saved = radar_store.save_products([self.product])
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["status"], "verified")
        self.assertEqual(saved[0]["advertised_discount_pct"], 50.0)
        self.assertIsNone(saved[0]["discount_pct"])
        self.assertIsNone(saved[0]["opportunity_score"])
        self.assertNotIn(radar_store.LOCK_PATH, self.blob.items)
        self.assertEqual(radar_store.get_products(query="auriculares")[0]["external_id"], "B000000001")


    def test_exact_forty_percent_verified_discount_is_eligible(self):
        product = {**self.product, "price": 60, "previous_price": 100}
        saved = radar_store.save_products([product])
        self.assertEqual(saved[0]["source_metadata"]["discount_status"], "verified")


    def test_verified_offer_is_queued_and_notification_state_is_persistent(self):
        saved = radar_store.save_products([self.product])
        self.assertEqual(saved[0]["source_metadata"]["telegram_notification"]["status"], "pending")
        pending = radar_store.get_pending_telegram_products()
        self.assertEqual([item["external_id"] for item in pending], ["B000000001"])
        radar_store.mark_telegram_notification("amazon", "B000000001", True)
        self.assertEqual(radar_store.get_pending_telegram_products(), [])
        stored = radar_store.get_products(query="auriculares")[0]
        self.assertEqual(stored["source_metadata"]["telegram_notification"]["status"], "sent")
        self.assertEqual(stored["source_metadata"]["telegram_notification"]["attempts"], 1)

    def test_catalog_keeps_10000_products_and_evicts_only_oldest(self):
        records = {}
        for index in range(radar_store.MAX_PRODUCTS):
            external_id = f"B{index:09d}"
            records[f"amazon:{external_id}"] = {
                "platform": "amazon",
                "external_id": external_id,
                "last_seen_at": f"{index:010d}",
            }
        self.blob.items[radar_store.CATALOG_PATH] = {
            "body": json.dumps({"schema_version": 1, "products": records}).encode("utf-8"),
            "etag": "catalog",
            "uploaded_at": datetime.now(timezone.utc),
        }
        newest = {**self.product, "external_id": "B999999999", "product_url": "https://www.amazon.com/dp/B999999999"}
        radar_store.save_products([newest])
        stored = json.loads(self.blob.items[radar_store.CATALOG_PATH]["body"].decode("utf-8"))["products"]
        self.assertEqual(radar_store.MAX_PRODUCTS, 10000)
        self.assertEqual(len(stored), 10000)
        self.assertIn("amazon:B999999999", stored)
        self.assertNotIn("amazon:B000000000", stored)

    def test_unverified_price_and_currency_are_not_presented_as_verified(self):
        product = {
            **self.product,
            "source_metadata": {"field_sources": {"title": "discovery", "category": "discovery"}},
        }
        saved = radar_store.save_products([product])
        self.assertEqual(saved[0]["status"], "pending_verification")
        self.assertIsNone(saved[0]["discount_pct"])
        self.assertIsNone(saved[0]["price_score"])
        self.assertIsNone(saved[0]["demand_score"])
        self.assertIsNone(saved[0]["trend_score"])
        self.assertIsNone(saved[0]["opportunity_score"])

    def test_product_history_records_only_verified_price_changes(self):
        first = radar_store.save_products([self.product])[0]
        changed = {
            **self.product,
            "price": 45,
            "source_metadata": self.product["source_metadata"],
        }
        second = radar_store.save_products([changed])[0]
        self.assertEqual(first["price_history_points"], 1)
        self.assertEqual(second["price_history_points"], 2)
        self.assertEqual(second["price_history"][-1]["price"], 45)
        self.assertEqual(second["discount_pct"], 10.0)
        self.assertEqual(second["advertised_discount_pct"], 55.0)

    def test_stable_price_requires_two_hours_between_history_points(self):
        with patch.object(radar_store, "_iso", return_value="2026-12-23T10:00:00+00:00"):
            first = radar_store._merge_product(self.product)
        with patch.object(radar_store, "_iso", return_value="2026-12-23T11:00:00+00:00"):
            second = radar_store._merge_product(self.product, first)
        with patch.object(radar_store, "_iso", return_value="2026-12-23T12:00:00+00:00"):
            third = radar_store._merge_product(self.product, second)
        self.assertEqual(first["price_history_points"], 1)
        self.assertEqual(second["price_history_points"], 1)
        self.assertEqual(third["price_history_points"], 2)
        self.assertEqual(third["trend_score"], 50.0)

    def test_state_counts_are_read_from_private_blob_catalog(self):
        radar_store.save_products([self.product], run_state={
            "status": "completed",
            "finished_at": "2026-12-23T18:00:00+00:00",
            "errors": [],
        })
        status = radar_store.get_status()
        self.assertEqual(status["total"], 1)
        self.assertEqual(status["verified"], 1)
        self.assertEqual(status["pending"], 0)
        self.assertEqual(status["amazon"], 1)
        self.assertEqual(status["aliexpress"], 0)
        self.assertEqual(status["last_run"]["status"], "completed")
        self.assertEqual(status["storage"], "vercel_blob_private")


    def test_catalog_sync_queue_includes_unsynced_and_failed_products(self):
        radar_store.save_products([self.product])
        pending = radar_store.get_pending_catalog_products()
        self.assertEqual([item["external_id"] for item in pending], ["B000000001"])
        radar_store.mark_catalog_sync([{
            "platform": "amazon", "external_id": "B000000001", "status": "failed",
            "error": "temporary database error",
        }])
        self.assertEqual(len(radar_store.get_pending_catalog_products()), 1)

    def test_catalog_sync_marks_synced_products_and_removes_them_from_backlog(self):
        radar_store.save_products([self.product])
        updated = radar_store.mark_catalog_sync([{
            "platform": "amazon", "external_id": "B000000001", "status": "synced",
        }])
        self.assertEqual(updated, 1)
        self.assertEqual(radar_store.get_pending_catalog_products(), [])
        stored = radar_store.get_products(query="auriculares")[0]
        sync = stored["source_metadata"]["catalog_sync"]
        self.assertEqual(sync["status"], "synced")
        self.assertEqual(sync["attempts"], 1)


    def test_skipped_unverified_title_returns_to_sync_queue_after_later_verification(self):
        pending = {
            **self.product,
            "source_metadata": {"field_sources": {"title": "discovery"}},
        }
        radar_store.save_products([pending])
        radar_store.mark_catalog_sync([{
            "platform": "amazon", "external_id": "B000000001", "status": "skipped",
            "error": "title_not_verified",
        }])
        self.assertEqual(radar_store.get_pending_catalog_products(), [])
        verified = {
            **self.product,
            "source_metadata": {"field_sources": {"title": "public_product_page"}},
        }
        radar_store.save_products([verified])
        self.assertEqual(
            [item["external_id"] for item in radar_store.get_pending_catalog_products()],
            ["B000000001"],
        )


if __name__ == "__main__":
    unittest.main()
