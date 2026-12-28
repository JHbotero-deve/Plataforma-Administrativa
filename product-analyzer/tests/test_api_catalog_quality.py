import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import api


class ApiCatalogQualityTests(unittest.TestCase):
    def _connection(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        return connection, cursor

    def test_products_endpoint_hides_unverified_prices_images_metrics_and_scores(self):
        connection, cursor = self._connection()
        with patch.object(api, "get_connection", return_value=connection):
            self.assertEqual(api.list_products(limit=50, offset=0), [])
        query = cursor.execute.call_args.args[0]
        for field in ("price", "currency", "rating", "reviews_count", "sales_estimate", "image_url", "previous_price"):
            self.assertIn(f"field_sources'->>'{field}'", query)
        self.assertIn("catalog_status", query)
        self.assertIn("THEN p.title ELSE NULL END AS title", query)
        self.assertIn("THEN p.description ELSE NULL END AS description", query)
        self.assertIn("THEN seller.name ELSE NULL END AS seller_name", query)
        self.assertIn("THEN COALESCE(p.image_gallery, '[]'::jsonb) ELSE '[]'::jsonb END AS image_gallery", query)
        self.assertIn("THEN p.stock ELSE NULL END AS stock", query)
        self.assertIn("THEN c.name ELSE NULL END AS category", query)
        self.assertIn("AS data_quality", query)
        connection.close.assert_called_once()

    def test_import_url_does_not_assume_usd_and_tracks_manual_metadata(self):
        payload = api.ProductImport(
            url="https://www.amazon.com/dp/B012345678",
            description="Descripción manual",
            previous_price=25,
            rating=4.5,
            reviews_count=8,
            sales_estimate=20,
            gallery_urls=["https://images.amazon.com/manual.jpg"],
        )
        self.assertIsNone(payload.currency)
        connection, cursor = self._connection()
        cursor.fetchone.return_value = {"id": 7, "title": "Producto de prueba"}
        product = {
            "platform": "amazon", "external_id": "B012345678",
            "title": "Producto de prueba", "category": None, "price": None,
            "currency": None, "image_url": None, "product_url": payload.url,
            "gallery_urls": [], "source_metadata": {"field_sources": {}, "manual_fields": []},
        }
        captured = {}
        def capture_enrichment(value):
            captured.update(value)
            return value
        with (
            patch.object(api, "import_url", return_value=product),
            patch.object(api, "enrich_product", side_effect=capture_enrichment),
            patch.object(api, "get_connection", return_value=connection),
            patch.object(api, "upsert_product", return_value=7),
            patch.object(api, "publish_catalog_product", return_value=None),
        ):
            api.import_product_from_url(payload)
        sources = captured["source_metadata"]["field_sources"]
        self.assertNotIn("currency", sources)
        for field in ("description", "previous_price", "rating", "reviews_count", "sales_estimate"):
            self.assertEqual(sources[field], "user")
        self.assertEqual(sources["image_url"], "user")
        self.assertIn("image_url", captured["source_metadata"]["manual_fields"])

    def test_top_opportunities_excludes_incomplete_unverified_and_stale_products(self):
        connection, cursor = self._connection()
        with patch.object(api, "get_connection", return_value=connection):
            self.assertEqual(api.top_opportunities(limit=12), [])
        query, parameters = cursor.execute.call_args.args
        self.assertIn("field_sources", query)
        self.assertIn("field_sources'->>'category' IN ('public_product_page', 'user')", query)
        self.assertIn("catalog_status", query)
        self.assertIn("field_sources'->>'title' IN ('public_product_page', 'user')", query)
        self.assertIn("field_sources'->>'price' IN ('public_product_page', 'user')", query)
        self.assertIn("field_sources'->>'image_url' IN ('public_product_page', 'user')", query)
        self.assertIn("LOWER(COALESCE(p.title, '')) NOT LIKE 'producto amazon %%'", query)
        self.assertIn("p.catalog_expires_at IS NULL OR p.catalog_expires_at > NOW()", query)
        self.assertIn("%enlace-de-la-imagen.jpg%", query)
        self.assertIn("p.product_url IS NOT NULL", query)
        self.assertEqual(parameters, (12,))
        connection.close.assert_called_once()


    def test_products_endpoint_preserves_gallery_for_admin_cards(self):
        connection, cursor = self._connection()
        with patch.object(api, "get_connection", return_value=connection):
            self.assertEqual(api.list_products(limit=50, offset=0), [])
        query = cursor.execute.call_args.args[0]
        self.assertIn("THEN COALESCE(p.image_gallery, '[]'::jsonb) ELSE '[]'::jsonb END AS image_gallery", query)
        self.assertIn("field_sources'->>'image_url'", query)

    def test_public_product_detail_rejects_stale_cards_and_hides_unverified_discounts(self):
        connection, cursor = self._connection()
        cursor.fetchone.return_value = None
        with patch.object(api, "get_connection", return_value=connection):
            with self.assertRaises(api.HTTPException):
                api.public_product(123)
        query = cursor.execute.call_args.args[0]
        self.assertIn("catalog_status", query)
        self.assertIn("catalog_status", query)
        self.assertIn("field_sources", query)
        self.assertIn("previous_price", query)
        self.assertIn("THEN p.description ELSE NULL END AS description", query)
        self.assertIn("THEN seller.name ELSE NULL END AS seller_name", query)
        self.assertIn("THEN COALESCE(p.image_gallery, '[]'::jsonb) ELSE '[]'::jsonb END AS image_gallery", query)
        self.assertIn("THEN p.stock ELSE NULL END AS stock", query)
        connection.close.assert_called_once()

    def test_affiliate_click_and_sitemap_exclude_stale_cards(self):
        connection, cursor = self._connection()
        cursor.fetchone.return_value = None
        with patch.object(api, "get_connection", return_value=connection):
            with self.assertRaises(api.HTTPException):
                api.affiliate_click({"product_id": 123})
        click_query = cursor.execute.call_args.args[0]
        self.assertIn("catalog_status", click_query)
        self.assertIn("catalog_status", click_query)
        connection.close.assert_called_once()

        connection, cursor = self._connection()
        with patch.object(api, "get_connection", return_value=connection):
            api.public_sitemap()
        sitemap_query = cursor.execute.call_args.args[0]
        self.assertIn("catalog_status", sitemap_query)
        self.assertIn("catalog_status", sitemap_query)
        connection.close.assert_called_once()



    def test_admin_can_archive_product_without_deleting_history(self):
        connection, cursor = self._connection()
        cursor.fetchone.return_value = {"id": 19}
        with patch.object(api, "get_connection", return_value=connection):
            result = api.archive_product(19)
        self.assertEqual(result, {"id": 19, "status": "archived"})
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any("UPDATE products" in statement and "is_active = FALSE" in statement for statement in statements))
        self.assertTrue(any("UPDATE published_cards" in statement and "is_published = FALSE" in statement for statement in statements))
        connection.commit.assert_called_once()
        connection.close.assert_called_once()

    def test_admin_sync_uses_the_locked_official_pipeline(self):
        result_data = {"status": "completed", "result": {"published": 3}}
        with patch("job_runner.run_job", return_value=result_data) as run:
            result = api.sync_catalog()
        run.assert_called_once_with("pipeline", include_result=True)
        self.assertEqual(result, result_data)

    def test_admin_sync_reports_an_existing_pipeline_run(self):
        with patch("job_runner.run_job", return_value={"status": "already_running"}):
            result = api.sync_catalog()
        self.assertEqual(result, {"status": "already_running"})

    def test_api_lifespan_does_not_start_persistent_background_tasks(self):
        async def check_lifespan():
            with (
                patch.object(api, "init_database"),
                patch.object(api, "ensure_draft_storage"),
                patch.object(api, "ensure_storefront_section_storage"),
                patch.object(api.asyncio, "create_task") as create_task,
            ):
                lifespan = api.lifespan(api.app)
                await lifespan.__aenter__()
                await lifespan.__aexit__(None, None, None)
                create_task.assert_not_called()
        asyncio.run(check_lifespan())

    def test_telegram_webhook_requires_and_validates_secret(self):
        class FakeRequest:
            def __init__(self, secret, update):
                self.headers = {"X-Telegram-Bot-Api-Secret-Token": secret}
                self.update = update

            async def json(self):
                return self.update

        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(api.HTTPException) as missing:
                asyncio.run(api.telegram_webhook(FakeRequest("", {})))
            self.assertEqual(missing.exception.status_code, 503)

        environment = {"TELEGRAM_WEBHOOK_SECRET": "verified-secret", "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "12345"}
        with patch.dict(os.environ, environment, clear=True):
            with self.assertRaises(api.HTTPException) as rejected:
                asyncio.run(api.telegram_webhook(FakeRequest("wrong-secret", {})))
            self.assertEqual(rejected.exception.status_code, 403)

            update = {"update_id": 1, "message": {"chat": {"id": 12345}, "text": "/buscar auriculares"}}
            with (
                patch.object(api, "_config_telegram", return_value=("token", "12345")),
                patch.object(api, "_claim_telegram_update", return_value=True) as claim,
                patch.object(api, "_finish_telegram_update") as finish,
                patch.object(api, "handle_telegram_update", return_value=True) as handler,
            ):
                result = asyncio.run(api.telegram_webhook(FakeRequest("verified-secret", update)))

            self.assertEqual(result, {"status": "ok"})
            claim.assert_called_once_with(1)
            handler.assert_called_once_with("token", "12345", "/buscar auriculares")
            finish.assert_called_once_with(1)

            with (
                patch.object(api, "_config_telegram", return_value=("token", "12345")),
                patch.object(api, "_claim_telegram_update", return_value=True),
                patch.object(api, "_finish_telegram_update") as failed_finish,
                patch.object(api, "handle_telegram_update", return_value=False),
            ):
                with self.assertRaises(api.HTTPException) as failed:
                    asyncio.run(api.telegram_webhook(FakeRequest("verified-secret", update)))
                self.assertEqual(failed.exception.status_code, 502)
                failed_finish.assert_called_once_with(1, "telegram_send_failed")

            with (
                patch.object(api, "_config_telegram", return_value=("token", "12345")),
                patch.object(api, "_claim_telegram_update", return_value=False) as duplicate_claim,
                patch.object(api, "handle_telegram_update") as duplicate_handler,
            ):
                duplicate = asyncio.run(api.telegram_webhook(FakeRequest("verified-secret", update)))
            self.assertEqual(duplicate, {"status": "duplicate"})
            duplicate_claim.assert_called_once_with(1)
            duplicate_handler.assert_not_called()

            with patch.object(api, "_allowed_chat", return_value=False), patch.object(api, "handle_telegram_update") as blocked_handler:
                blocked = asyncio.run(api.telegram_webhook(FakeRequest("verified-secret", update)))
            self.assertEqual(blocked, {"status": "ignored"})
            blocked_handler.assert_not_called()

    def test_pipeline_metrics_does_not_report_a_synthetic_successful_run(self):
        connection, cursor = self._connection()
        rows = [{"platform": "amazon", "product_count": 2, "with_url": 4, "stale": 1, "last_update": None}]
        cursor.fetchall.return_value = rows
        with patch.object(api, "get_connection", return_value=connection):
            result = api.pipeline_metrics()
        self.assertIsNone(result["latest"])
        self.assertEqual(result["platforms"], rows)
        query = cursor.execute.call_args.args[0]
        self.assertIn("AS with_url", query)
        self.assertIn("AS stale", query)
        connection.close.assert_called_once()


    def test_affiliate_click_persists_the_actual_tracking_destination(self):
        connection, cursor = self._connection()
        cursor.fetchone.side_effect = [
            {
                "product_url": "https://www.amazon.com/dp/B012345678",
                "affiliate_url": None,
                "card_url": "https://www.amazon.com/dp/B012345678",
                "platform": "amazon",
                "est_comm": 0,
            },
            {"id": 42},
        ]
        with (
            patch.object(api, "get_connection", return_value=connection),
            patch("affiliate_links.build_affiliate_url", return_value="https://www.amazon.com/dp/B012345678?tag=central-20"),
        ):
            result = api.affiliate_click({"product_id": 9})
        self.assertEqual(result["click_id"], 42)
        self.assertTrue(result["tracking"])
        insert = cursor.execute.call_args_list[1]
        self.assertIn("INSERT INTO affiliate_clicks(product_id, platform, target_url)", insert.args[0])
        self.assertEqual(insert.args[1], (9, "amazon", "https://www.amazon.com/dp/B012345678?tag=central-20"))
        connection.commit.assert_called_once()

    def test_affiliate_earnings_separates_confirmed_commission_from_catalog_estimate(self):
        connection, cursor = self._connection()
        cursor.fetchone.side_effect = [
            {"clicks": 12, "conversions": 2, "confirmed_commission_cop": 35000},
            {"products_with_verified_estimate": 3, "potential_estimated_commission_cop": 90000},
        ]
        with patch.object(api, "get_connection", return_value=connection):
            result = api.affiliate_earnings()
        self.assertEqual(result, {
            "clicks": 12,
            "conversions": 2,
            "confirmed_commission_cop": 35000.0,
            "products_with_verified_estimate": 3,
            "potential_estimated_commission_cop": 90000.0,
            "currency": "COP",
            "estimate_is_revenue": False,
        })
        queries = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn("SUM(commission_earned)", queries[0])
        self.assertIn("field_sources'->>'estimated_commission_cop' IN ('affiliate_program', 'user')", queries[1])
        self.assertIn("~ '^[0-9]+([.][0-9]+)?
    unittest.main()
", queries[1])
        connection.close.assert_called_once()

    def test_affiliate_click_history_includes_the_recorded_destination(self):
        connection, cursor = self._connection()
        with patch.object(api, "get_connection", return_value=connection):
            self.assertEqual(api.list_affiliate_clicks(limit=10), [])
        query = cursor.execute.call_args.args[0]
        self.assertIn("ac.target_url", query)
        self.assertIn("ac.commission_earned", query)
        connection.close.assert_called_once()

if __name__ == "__main__":
    unittest.main()
