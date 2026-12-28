import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import marketplace_ingestion
import radar_store


class MarketplaceIngestionTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Auriculares Bluetooth",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 29.99,
            "previous_price": 60.00,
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
                },
                "enrichment_status": "complete",
            },
        }

    def test_scheduled_notifications_send_only_pending_verified_offers(self):
        product = {**self.candidate, "status": "verified"}
        with (
            patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}),
            patch.object(marketplace_ingestion, "get_pending_telegram_products", side_effect=[[product], []]),
            patch("telegram_alert._send_product", return_value=True) as send,
        ):
            result = marketplace_ingestion.notify_pending_telegram_products()
        self.assertEqual(result, {"status": "sent", "sent": 1, "failed": 0, "pending": 0})
        send.assert_called_once_with("test-token", "123", product)

    def test_scheduled_notifications_remain_pending_when_telegram_is_not_configured(self):
        product = {**self.candidate, "status": "verified"}
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(marketplace_ingestion, "get_pending_telegram_products", return_value=[product]),
            patch("telegram_alert._send_product") as send,
        ):
            result = marketplace_ingestion.notify_pending_telegram_products()
        self.assertEqual(result, {"status": "not_configured", "sent": 0, "failed": 0, "pending": 1})
        send.assert_not_called()

    def test_discovery_persists_candidates_before_catalog_sync(self):
        stored = [{**self.candidate, "status": "verified", "missing_fields": [], "_new_discovery": True}]
        def search_candidates(platform, query, category, limit):
            return [self.candidate] if platform == "amazon" and query == "accesorios electronicos" else []

        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=search_candidates) as search,
            patch.object(marketplace_ingestion, "enrich_product", return_value=self.candidate),
            patch.object(marketplace_ingestion, "save_products", return_value=stored) as save,
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", return_value={"status": "completed", "imported": 0, "published": 0, "skipped": 0, "errors": [], "platforms": {}}),
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=5, categories=["tecnologia"])
        self.assertEqual(search.call_count, 12)
        self.assertTrue(all(call.args[2] == "tecnologia" for call in search.call_args_list))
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
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", return_value={"status": "no_products", "imported": 0, "published": 0, "skipped": 0, "errors": [], "platforms": {}}),
            patch.object(marketplace_ingestion, "save_run_state") as save_state,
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
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", return_value={"status": "no_products", "imported": 0, "published": 0, "skipped": 0, "errors": [], "platforms": {}}),
            patch.object(marketplace_ingestion, "save_run_state") as save_state,
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=5, categories=["tecnologia"])
        self.assertEqual(result["amazon"]["status"], "empty")
        self.assertEqual(result["aliexpress"]["status"], "empty")
        save_state.assert_called_once()
        self.assertEqual(save_state.call_args.args[0]["status"], "empty")

    def test_search_import_uses_both_platforms_and_persists_candidates(self):
        verified = {**self.candidate, "source_metadata": self.candidate["source_metadata"]}
        stored = [{**verified, "status": "verified", "_new_discovery": True}]
        def search_candidates(platform, query, category, limit):
            return [self.candidate] if platform == "amazon" else []

        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=search_candidates) as search,
            patch.object(marketplace_ingestion, "enrich_product", return_value=verified),
            patch.object(marketplace_ingestion, "save_products", return_value=stored) as save,
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=8, category="tecnologia")
        self.assertEqual(search.call_count, 2)
        self.assertEqual(result["found"], 1)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["products"][0]["status"], "verified")
        self.assertEqual(result["updated"], 0)
        save.assert_called_once()

    def test_search_reports_provider_error_without_fake_search_fallback(self):
        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=RuntimeError("HTTP 403")),
            patch.object(marketplace_ingestion, "save_products", return_value=[]) as save,
            patch.object(marketplace_ingestion, "save_run_state"),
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
            patch.object(marketplace_ingestion, "save_run_state") as save_state,
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=4, category="accesorios")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["found"], 0)
        save.assert_called_once()
        self.assertEqual(save.call_args.args[0], [])
        self.assertEqual(save_state.call_args.args[0]["status"], "empty")

    def test_default_automatic_discovery_rotates_from_persisted_category_state(self):
        with (
            patch.dict("os.environ", {"CENTRAL_INGESTION_ROTATION": "slot"}, clear=True),
            patch.object(marketplace_ingestion, "get_radar_last_run", return_value={"categories": ["calzado"]}),
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[]) as search,
            patch.object(marketplace_ingestion, "save_products", return_value=[]),
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", return_value={"status": "no_products", "imported": 0, "published": 0, "skipped": 0, "errors": [], "platforms": {}}),
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=5)
        self.assertEqual(search.call_count, 10)
        self.assertEqual(result["amazon"]["status"], "empty")
        self.assertEqual(result["aliexpress"]["status"], "empty")
        self.assertEqual(search.call_args_list[0].args[2], "accesorios")

    def test_discovery_persists_more_than_eight_products_per_marketplace(self):
        def search_candidates(platform, query, category, limit):
            if query != marketplace_ingestion.DISCOVERY_QUERIES[0][1][0]:
                return []
            prefix = "A" if platform == "amazon" else "X"
            return [
                {
                    **self.candidate,
                    "platform": platform,
                    "external_id": f"{prefix}{index:09d}",
                    "product_url": (
                        f"https://www.amazon.com/dp/{prefix}{index:09d}"
                        if platform == "amazon"
                        else f"https://www.aliexpress.com/item/{index + 1005000000000000}.html"
                    ),
                }
                for index in range(12)
            ]

        stored = [
            {**self.candidate, "platform": platform, "external_id": f"{platform}-{index}", "_new_discovery": True}
            for platform in ("amazon", "aliexpress")
            for index in range(12)
        ]
        with (
            patch.object(marketplace_ingestion, "_search_candidates", side_effect=search_candidates),
            patch.object(marketplace_ingestion, "enrich_product", side_effect=lambda item, force=False: item),
            patch.object(marketplace_ingestion, "save_products", return_value=stored) as save,
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", return_value={"status": "completed", "imported": 0, "published": 0, "skipped": 0, "errors": [], "platforms": {}}),
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            marketplace_ingestion.run_marketplace_ingestion(target_per_platform=50, categories=["tecnologia"])
        self.assertEqual(len(save.call_args.args[0]), 24)


    def test_search_import_returns_only_new_products_and_counts_existing_updates(self):
        updated = {**self.candidate, "status": "verified", "_new_discovery": False}
        with (
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[self.candidate]),
            patch.object(marketplace_ingestion, "enrich_product", return_value=self.candidate),
            patch.object(marketplace_ingestion, "save_products", return_value=[updated]),
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            result = marketplace_ingestion.search_and_import("auriculares", limit=50, category="tecnologia")
        self.assertEqual(result["found"], 0)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["products"], [])

    def test_discovery_delegates_publication_to_catalog_sync_adapter(self):
        with (
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[]),
            patch.object(marketplace_ingestion, "save_products", return_value=[]),
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", return_value={"status": "no_products", "imported": 0, "published": 0, "skipped": 0, "errors": [], "platforms": {}}) as sync,
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=50, categories=["tecnologia"])
        sync.assert_called_once()
        self.assertEqual(result["amazon"]["published"], 0)
        self.assertEqual(result["aliexpress"]["published"], 0)

    def test_enrichment_does_not_invent_title_price_currency_or_image(self):
        candidate = {
            "platform": "aliexpress",
            "external_id": "1005001234567890",
            "product_url": "https://www.aliexpress.com/item/1005001234567890.html",
            "source_metadata": {"field_sources": {}},
        }
        with patch.object(marketplace_ingestion, "enrich_product", return_value=candidate):
            result = marketplace_ingestion._enrich_candidate(candidate, "aliexpress", "hogar", "organizador cocina")
        self.assertIsNone(result.get("title"))
        self.assertIsNone(result.get("price"))
        self.assertIsNone(result.get("currency"))
        self.assertIsNone(result.get("image_url"))
        self.assertEqual(result["status"], "pending_verification")
        self.assertEqual(set(result["source_metadata"]["missing_fields"]), {"title", "price", "previous_price", "currency", "image_url", "category"})

    def test_radar_store_does_not_synthesize_missing_catalog_fields(self):
        product = {
            "platform": "aliexpress",
            "external_id": "1005001234567890",
            "product_url": "https://www.aliexpress.com/item/1005001234567890.html",
            "category": "hogar",
            "title": "Organizador de cocina",
            "source_metadata": {"field_sources": {"title": "public_product_page"}},
        }
        result = radar_store._merge_product(product)
        self.assertIsNone(result.get("price"))
        self.assertIsNone(result.get("currency"))
        self.assertIsNone(result.get("image_url"))
        self.assertIsNone(result.get("previous_price"))
        self.assertEqual(result["status"], "pending_verification")
        self.assertIn("price", result["missing_fields"])
        self.assertIn("currency", result["missing_fields"])
        self.assertIn("image_url", result["missing_fields"])

    def test_publication_requires_verified_discount_and_real_image(self):
        product = {
            "status": "verified",
            "title": "Organizador de cocina",
            "price": 40,
            "previous_price": 100,
            "currency": "USD",
            "image_url": "https://images.example.org/product.jpg",
            "category": "hogar",
            "product_url": "https://www.aliexpress.com/item/1005001234567890.html",
            "source_metadata": {"field_sources": {
                "title": "public_product_page",
                "price": "public_product_page",
                "previous_price": "public_product_page",
                "currency": "public_product_page",
                "image_url": "public_product_page",
                "category": "public_product_page",
            }},
        }
        self.assertTrue(marketplace_ingestion._is_publication_eligible(product))
        product["source_metadata"]["field_sources"]["image_url"] = "discovery"
        self.assertFalse(marketplace_ingestion._is_publication_eligible(product))
        product["source_metadata"]["field_sources"]["image_url"] = "public_product_page"
        product["previous_price"] = 60
        self.assertFalse(marketplace_ingestion._is_publication_eligible(product))

    def test_enrichment_requires_verified_previous_price_and_discount_over_40_percent(self):
        candidate = {
            **self.candidate,
            "previous_price": None,
            "source_metadata": {"field_sources": {
                "title": "public_product_page",
                "price": "public_product_page",
                "currency": "public_product_page",
                "image_url": "public_product_page",
                "category": "public_product_page",
            }},
        }
        with patch.object(marketplace_ingestion, "enrich_product", return_value=candidate):
            missing = marketplace_ingestion._enrich_candidate(candidate, "amazon", "tecnologia", "auriculares")
        self.assertEqual(missing["status"], "pending_verification")
        self.assertIn("previous_price", missing["source_metadata"]["missing_fields"])
        self.assertEqual(missing["source_metadata"]["discount_status"], "unverified")
        exact_40 = {**self.candidate, "price": 60, "previous_price": 100}
        with patch.object(marketplace_ingestion, "enrich_product", return_value=exact_40):
            result = marketplace_ingestion._enrich_candidate(exact_40, "amazon", "tecnologia", "auriculares")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["source_metadata"]["discount_pct"], 40)
        self.assertEqual(result["source_metadata"]["discount_status"], "verified")
        self.assertTrue(marketplace_ingestion._is_publication_eligible(result))

    def test_radar_store_requires_verified_previous_price(self):
        product = {
            **self.candidate,
            "previous_price": None,
            "source_metadata": {"field_sources": {
                "title": "public_product_page",
                "price": "public_product_page",
                "currency": "public_product_page",
                "image_url": "public_product_page",
                "category": "public_product_page",
            }},
        }
        result = radar_store._merge_product(product)
        self.assertEqual(result["status"], "pending_verification")
        self.assertIn("previous_price", result["missing_fields"])
        self.assertEqual(result["source_metadata"]["discount_status"], "unverified")


    def test_radar_verified_products_are_imported_and_published_to_catalog(self):
        product = {
            **self.candidate,
            "status": "verified",
            "last_seen_at": "2026-12-28T20:00:00+00:00",
            "source_metadata": {
                "field_sources": {
                    "title": "public_product_page",
                    "price": "public_product_page",
                    "previous_price": "public_product_page",
                    "currency": "public_product_page",
                    "image_url": "public_product_page",
                    "category": "public_product_page",
                },
                "missing_fields": [],
            },
        }
        connection = MagicMock()
        saved = {
            "id": 42,
            "title": product["title"],
            "current_price": product["price"],
            "previous_price": product["previous_price"],
            "currency": product["currency"],
            "image_url": product["image_url"],
            "source_metadata": product["source_metadata"],
            "product_url": product["product_url"],
            "affiliate_url": product["product_url"],
            "platform": "amazon",
            "category": "tecnologia",
        }
        connection.cursor.return_value.__enter__.return_value.fetchone.side_effect = [None, saved]
        with (
            patch("db.get_connection", return_value=connection),
            patch("db.upsert_product", return_value=42) as upsert,
            patch("pricing.publish_catalog_product", return_value={"publication_type": "offer"}) as publish,
            patch.object(marketplace_ingestion, "mark_catalog_sync"),
        ):
            result = marketplace_ingestion.sync_radar_products_to_catalog([product])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["published"], 1)
        upsert.assert_called_once()
        publish.assert_called_once()
        connection.commit.assert_called_once()
        connection.close.assert_called_once()


    def test_radar_sync_does_not_duplicate_unchanged_price_history(self):
        product = {
            **self.candidate,
            "status": "verified",
            "source_metadata": {
                "field_sources": {
                    "title": "public_product_page",
                    "price": "public_product_page",
                    "previous_price": "public_product_page",
                    "currency": "public_product_page",
                    "image_url": "public_product_page",
                    "category": "public_product_page",
                },
                "missing_fields": [],
            },
        }
        connection = MagicMock()
        saved = {
            "id": 44, "title": product["title"], "current_price": product["price"],
            "previous_price": product["previous_price"], "currency": product["currency"],
            "image_url": product["image_url"], "source_metadata": product["source_metadata"],
            "product_url": product["product_url"], "affiliate_url": product["product_url"],
            "platform": "amazon", "category": "tecnologia",
        }
        connection.cursor.return_value.__enter__.return_value.fetchone.side_effect = [
            {"current_price": product["price"]}, saved
        ]
        with (
            patch("db.get_connection", return_value=connection),
            patch("db.upsert_product", return_value=44) as upsert,
            patch("pricing.publish_catalog_product", return_value={"publication_type": "offer"}),
            patch.object(marketplace_ingestion, "mark_catalog_sync"),
        ):
            result = marketplace_ingestion.sync_radar_products_to_catalog([product])
        self.assertEqual(result["published"], 1)
        self.assertIsNone(upsert.call_args.args[3]["price"])



    def test_radar_does_not_import_search_snippet_as_real_product_title(self):
        product = {
            **self.candidate,
            "source_metadata": {
                "field_sources": {"title": "discovery"},
                "missing_fields": ["title", "price", "previous_price"],
            },
        }
        connection = MagicMock()
        with (
            patch("db.get_connection", return_value=connection),
            patch("db.upsert_product") as upsert,
            patch.object(marketplace_ingestion, "mark_catalog_sync"),
        ):
            result = marketplace_ingestion.sync_radar_products_to_catalog([product])
        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["skipped"], 1)
        upsert.assert_not_called()
        connection.close.assert_called_once()


    def test_radar_partial_products_enter_internal_catalog_without_publication(self):
        product = {
            **self.candidate,
            "status": "pending_verification",
            "previous_price": None,
            "source_metadata": {
                "field_sources": {"title": "public_product_page", "price": "public_product_page"},
                "missing_fields": ["previous_price", "currency", "image_url", "category"],
            },
        }
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value.fetchone.return_value = None
        with (
            patch("db.get_connection", return_value=connection),
            patch("db.upsert_product", return_value=43) as upsert,
            patch("pricing.publish_catalog_product") as publish,
            patch.object(marketplace_ingestion, "mark_catalog_sync"),
        ):
            result = marketplace_ingestion.sync_radar_products_to_catalog([product])
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["published"], 0)
        upsert.assert_called_once()
        publish.assert_not_called()
        sql_calls = connection.cursor.return_value.__enter__.return_value.execute.call_args_list
        self.assertTrue(any("is_published = FALSE" in call.args[0] for call in sql_calls))

    def test_scheduled_discovery_uses_multiple_queries_for_each_rotating_category(self):
        with (
            patch.dict("os.environ", {"CENTRAL_CATEGORY_QUERY_LIMIT": "6", "CENTRAL_INGESTION_ROTATION": "slot"}),
            patch.object(marketplace_ingestion, "_next_discovery_batch", return_value=[
                ("tecnologia", ["consulta uno", "consulta dos", "consulta tres", "consulta cuatro", "consulta cinco", "consulta seis"])
            ]),
            patch.object(marketplace_ingestion, "_enabled_platforms", return_value=("amazon", "aliexpress")),
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[]) as search,
            patch.object(marketplace_ingestion, "save_products", return_value=[]),
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", return_value={
                "status": "no_products", "imported": 0, "published": 0, "skipped": 0,
                "errors": [], "platforms": {},
            }),
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            result = marketplace_ingestion.run_marketplace_ingestion(target_per_platform=50)
        self.assertEqual(search.call_count, 12)
        self.assertEqual({call.args[3] for call in search.call_args_list}, {9})
        self.assertIn("catalog_sync", result)


    def test_scheduled_discovery_syncs_existing_backlog_and_current_products(self):
        old_product = {**self.candidate, "external_id": "B000000002"}
        new_product = {**self.candidate, "external_id": "B000000003"}
        captured = {}
        def capture(products):
            captured["products"] = products
            return {
                "status": "completed", "imported": len(products), "published": 0, "skipped": 0,
                "errors": [], "platforms": {},
            }

        with (
            patch.dict("os.environ", {"CENTRAL_INGESTION_ROTATION": "slot"}),
            patch.object(marketplace_ingestion, "_next_discovery_batch", return_value=[("tecnologia", ["auriculares"])]),
            patch.object(marketplace_ingestion, "_enabled_platforms", return_value=("amazon",)),
            patch.object(marketplace_ingestion, "_search_candidates", return_value=[]),
            patch.object(marketplace_ingestion, "save_products", return_value=[new_product]),
            patch.object(marketplace_ingestion, "get_pending_catalog_products", return_value=[old_product]),
            patch.object(marketplace_ingestion, "sync_radar_products_to_catalog", side_effect=capture),
            patch.object(marketplace_ingestion, "save_run_state"),
        ):
            marketplace_ingestion.run_marketplace_ingestion(target_per_platform=50)
        keys = {(item["platform"], item["external_id"]) for item in captured["products"]}
        self.assertIn(("amazon", "B000000002"), keys)
        self.assertIn(("amazon", "B000000003"), keys)


if __name__ == "__main__":
    unittest.main()
