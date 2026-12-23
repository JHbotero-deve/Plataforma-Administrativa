import os
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import notifications
import telegram_alert
import url_import


class TelegramPollingLockTests(unittest.TestCase):
    def test_chat_allowlist_accepts_private_and_alert_destinations(self):
        with patch.dict("os.environ", {
            "TELEGRAM_CHAT_ID": "6008260829",
            "TELEGRAM_ALERT_CHAT_ID": "-1003890663047",
        }, clear=True):
            self.assertTrue(telegram_alert._allowed_chat("6008260829"))
            self.assertTrue(telegram_alert._allowed_chat("-1003890663047"))
            self.assertTrue(telegram_alert._allowed_chat("99999"))
        with patch.dict("os.environ", {"TELEGRAM_CHAT_ID": "*"}, clear=True):
            self.assertTrue(telegram_alert._allowed_chat("12345"))
        with patch.dict("os.environ", {"CHAT_ID": "-1003890663047"}, clear=True):
            self.assertTrue(telegram_alert._allowed_chat("-1003890663047"))

    def test_alert_notifications_prefer_the_channel_destination(self):
        with patch.dict("os.environ", {
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "6008260829",
            "TELEGRAM_ALERT_CHAT_ID": "-1003890663047",
        }, clear=True):
            self.assertEqual(
                notifications._config(),
                ("token", "-1003890663047"),
            )

    def test_run_bot_exits_when_polling_is_disabled(self):
        with (
            patch.dict("os.environ", {"ENABLE_TELEGRAM_POLLING": "false"}, clear=True),
            patch.object(telegram_alert.requests, "get") as get_updates,
            patch.object(telegram_alert, "init_database") as initialize,
            patch("builtins.print"),
        ):
            telegram_alert.run_bot()
        get_updates.assert_not_called()
        initialize.assert_not_called()


class TelegramCommandTests(unittest.TestCase):
    def test_plain_aliexpress_message_preserves_the_title_before_short_url(self):
        message = (
            "He encontrado esto en AliExpress: DAREVIE Maillot de Ciclismo "
            "de manga larga para hombre y mujer, Jersey transpirable de talla pequeña "
            "con FPS 50 +, nivel de entrenamiento\n"
            "https://s.click.aliexpress.com/e/_mLyQD6R"
        )
        with (
            patch.object(telegram_alert, "_add_url", return_value=(7, {"title": "DAREVIE"}, 75)) as add,
            patch.object(telegram_alert, "_send_imported", return_value=True) as send_imported,
        ):
            result = telegram_alert._handle("token", "chat", message)
        self.assertTrue(result)
        add.assert_called_once_with(
            "https://s.click.aliexpress.com/e/_mLyQD6R",
            title="DAREVIE Maillot de Ciclismo de manga larga para hombre y mujer, Jersey transpirable de talla pequeña con FPS 50 +, nivel de entrenamiento",
        )
        send_imported.assert_called_once()

    def test_add_without_arguments_returns_usage_instead_of_import_error(self):
        send = MagicMock(return_value=True)

        with patch.object(telegram_alert, "_send", send):
            result = telegram_alert._handle("token", "chat", "/agregar")

        self.assertTrue(result)
        self.assertIn("/agregar URL", send.call_args.args[2])

    def test_rellenar_runs_public_discovery_for_both_marketplaces(self):
        send = MagicMock(return_value=True)
        outcome = {
            "amazon": {"received": 1, "verified_and_saved": 1, "pending_public_verification": 0, "status": "completed"},
            "aliexpress": {"received": 0, "verified_and_saved": 0, "pending_public_verification": 0, "status": "error", "errors": ["tecnologia: HTTPError: HTTP 403"]},
        }
        with (
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=outcome) as discover,
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/rellenar"))
        discover.assert_called_once_with(target_per_platform=int(os.getenv("CENTRAL_REFILL_TARGET", "100")), categories=None)
        self.assertIn("Amazon: recibidos 1, guardados 1", send.call_args.args[2])
        self.assertIn("AliExpress: recibidos 0, guardados 0, pendientes 0", send.call_args.args[2])
        self.assertIn("Errores: 1", send.call_args.args[2])
        self.assertIn("HTTPError: HTTP 403", send.call_args.args[2])

    def test_search_command_uses_only_local_catalog(self):
        send = MagicMock(return_value=True)
        products = [{"title": "Auriculares", "current_price": 25, "currency": "USD"}]

        with (
            patch.object(telegram_alert, "_search_products", return_value=products) as search,
            patch.object(telegram_alert, "_send", send),
            patch.object(telegram_alert, "_send_product", return_value=True) as send_product,
        ):
            result = telegram_alert._handle("token", "chat", "/buscar auriculares")

        self.assertTrue(result)
        search.assert_called_once_with("auriculares", limit=int(os.getenv("CENTRAL_BOT_SEARCH_LIMIT", "50")))
        send_product.assert_called_once()
        send.assert_not_called()

    def test_search_command_discovers_both_marketplaces_when_catalog_has_no_match(self):
        with (
            patch.object(telegram_alert, "_search_products", return_value=[]),
            patch.object(telegram_alert, "_search_and_publish", return_value=True) as discover,
        ):
            result = telegram_alert._handle("token", "chat", "/buscar teclado")

        self.assertTrue(result)
        discover.assert_called_once_with("token", "chat", "teclado")

    def test_discover_command_uses_explicit_category_and_query(self):
        with patch.object(telegram_alert, "_search_and_publish", return_value=True) as discover:
            result = telegram_alert._handle("token", "chat", "/descubrir calzado|tenis")

        self.assertTrue(result)
        discover.assert_called_once_with("token", "chat", "calzado|tenis")

    def test_search_matches_category_as_well_as_title(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [{"title": "Zapato", "category": "calzado"}]

        with patch.object(telegram_alert, "get_connection", return_value=connection):
            products = telegram_alert._search_products("calzado")

        query, parameters = cursor.execute.call_args.args
        self.assertIn("p.title ILIKE %s OR COALESCE(c.name, '') ILIKE %s", query)
        self.assertEqual(parameters, ("%calzado%", "%calzado%", int(os.getenv("CENTRAL_BOT_SEARCH_LIMIT", "50"))))
        self.assertEqual(products, cursor.fetchall.return_value)
        connection.close.assert_called_once()

    def test_publish_command_explains_studio_workflow(self):
        send = MagicMock(return_value=True)

        with patch.object(telegram_alert, "_send", send):
            result = telegram_alert._handle("token", "chat", "/publicar")

        self.assertTrue(result)
        self.assertEqual(send.call_args.args[2], "Usa /help.")

    def test_url_first_queue_does_not_guess_marketplace_currency(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            queue = Path(directory) / "queue.jsonl"
            with patch.object(telegram_alert, "_queue_path", return_value=queue):
                amazon = telegram_alert._enqueue_url_first("https://www.amazon.com/dp/B000000001")
                aliexpress = telegram_alert._enqueue_url_first("https://www.aliexpress.com/item/1005001234567890.html")
        self.assertIsNone(amazon["currency"])
        self.assertIsNone(aliexpress["currency"])

    def test_add_accepts_a_plain_product_url(self):
        product = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Producto",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": None,
        }
        conn = MagicMock()

        with (
            patch.object(telegram_alert, "import_url", return_value=product) as import_mock,
            patch.object(telegram_alert, "enrich_product", return_value=product),
            patch.object(telegram_alert, "get_connection", return_value=conn),
            patch.object(telegram_alert, "upsert_product", return_value=7) as upsert,
        ):
            result, saved_product, score = telegram_alert._add_url(
                "https://www.amazon.com/dp/B000000001"
            )

        self.assertEqual(result, 7)
        self.assertIs(saved_product, product)
        self.assertIsNone(score)
        self.assertEqual(upsert.call_args.args[1:3], ("amazon", "otros"))
        self.assertIsNone(import_mock.call_args.kwargs["currency"])
        conn.close.assert_called_once()

    def test_send_error_does_not_log_the_bot_token(self):
        token = "123456:example-secret"
        output = io.StringIO()

        with (
            patch.object(
                telegram_alert.requests,
                "post",
                side_effect=telegram_alert.requests.ConnectionError(
                    f"https://api.telegram.org/bot{token}/sendMessage"
                ),
            ),
            contextlib.redirect_stdout(output),
        ):
            result = telegram_alert._send(token, "chat", "mensaje")

        self.assertFalse(result)
        self.assertNotIn(token, output.getvalue())


    def test_search_without_term_lists_imported_catalog(self):
        products = [{"title": "Auriculares inalámbricos"}]
        send = MagicMock(return_value=True)
        send_product = MagicMock(return_value=True)
        with (
            patch.object(telegram_alert, "_search_products", return_value=products) as search,
            patch.object(telegram_alert, "_send", send),
            patch.object(telegram_alert, "_send_product", send_product),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar"))
        search.assert_called_once_with("", limit=int(os.getenv("CENTRAL_BOT_SEARCH_LIMIT", "50")))
        send.assert_not_called()
        self.assertEqual(send_product.call_count, 1)

    def test_catalog_status_reports_total_active_inactive_and_url_counts(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = {"total": 500, "active": 2, "inactive": 498}
        send = MagicMock(return_value=True)
        with (
            patch.object(telegram_alert, "get_connection", return_value=connection),
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/estado"))
        message = send.call_args.args[2]
        self.assertIn("Total: 500 | Activos: 2 | Inactivos: 498", message)
        self.assertIn("Cola local:", message)

    def test_top_products_excludes_unverified_and_placeholder_catalog_rows(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch.object(telegram_alert, "get_connection", return_value=connection):
            self.assertEqual(telegram_alert._top_products(limit=8), [])
        query, parameters = cursor.execute.call_args.args
        self.assertIn("p.is_active = TRUE", query)
        self.assertIn("p.product_url IS NOT NULL", query)
        self.assertIn("p.product_url IS NOT NULL", query)
        self.assertEqual(parameters, (8,))
        connection.close.assert_called_once()

    def test_unverified_legacy_metrics_are_not_displayed_as_real(self):
        message = telegram_alert._format_product({
            "title": "Auriculares",
            "current_price": 24.99,
            "currency": "USD",
            "rating": 4.8,
            "reviews_count": 128,
            "sales_estimate": 450,
            "source_metadata": {"metadata_source": "legacy_marketplace_api"},
        })
        self.assertIn("Rating: N/D | Reseñas: N/D | Ventas: N/D", message)
        self.assertIn("demanda N/D, tendencia N/D", message)
        self.assertIn("Oportunidad estimada", message)
        self.assertIn("provisional", message)

    def test_verified_marketplace_metrics_are_displayed_with_provenance(self):
        message = telegram_alert._format_product({
            "title": "Auriculares",
            "current_price": 24.99,
            "currency": "USD",
            "rating": 4.8,
            "reviews_count": 128,
            "sales_estimate": 450,
            "price_score": 70,
            "demand_score": 90,
            "trend_score": 60,
            "source_metadata": {
                "price_history_points": 3,
                "field_sources": {
                    "rating": "public_product_page",
                    "reviews_count": "public_product_page",
                    "sales_estimate": "user",
                },
            },
        })
        self.assertIn("Rating: 4.8 | Reseñas: 128 | Ventas: 450", message)
        self.assertIn("demanda 90.0, tendencia 60.0", message)
        self.assertNotIn("provisional", message)

    def test_stale_product_is_marked_for_price_revalidation(self):
        message = telegram_alert._format_product({
            "title": "Auriculares",
            "current_price": 24.99,
            "currency": "USD",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "source_metadata": {"catalog_status": "stale"},
        })
        self.assertIn("precio pendiente de verificación", message)


class TelegramApiResponseTests(unittest.TestCase):
    def test_http_success_with_telegram_rejection_is_not_reported_as_sent(self):
        response = MagicMock(ok=True, status_code=200)
        response.json.return_value = {"ok": False, "description": "chat not found"}

        with patch.object(notifications.requests, "post", return_value=response):
            result = notifications._post_telegram("token", "sendMessage", {}, 5)

        self.assertFalse(result)

    def test_publication_notification_uses_text_without_marketplace_media_or_preview(self):
        with (
            patch.object(notifications, "_config", return_value=("token", "chat")),
            patch.object(notifications, "_post_telegram", return_value=True) as post,
        ):
            result = notifications.send_telegram_publication({
                "title": "Auriculares",
                "subtitle": "40% de descuento",
                "description": "Cancelación de ruido",
                "price_display": "60.00 USD",
                "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
                "seller_name": "Amazon Marketplace",
                "seller_url": "https://www.amazon.com",
                "store_url": "https://central-7ykr.vercel.app/producto/auriculares-1",
            })

        self.assertTrue(result)
        self.assertEqual(post.call_args.args[1], "sendMessage")
        payload = post.call_args.args[2]
        self.assertNotIn("photo", payload)
        self.assertTrue(payload["disable_web_page_preview"])
        self.assertIn("60.00 USD", payload["text"])
        self.assertIn("Amazon Marketplace", payload["text"])
        self.assertIn("Cancelación de ruido", payload["text"])

    def test_telegram_product_images_are_not_attached_but_remain_catalog_metadata(self):
        product = {
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "image_gallery": ["https://ae01.alicdn.com/photo.jpg"],
        }
        self.assertEqual(telegram_alert._product_images(product), [])
        self.assertTrue(telegram_alert._has_product_image(product))

    def test_telegram_bot_messages_disable_link_previews(self):
        response = MagicMock(ok=True, status_code=200)
        response.json.return_value = {"ok": True}
        with patch.object(telegram_alert.requests, "post", return_value=response) as post:
            self.assertTrue(telegram_alert._send("token", "chat", "https://www.amazon.com/dp/B000000001"))
        self.assertTrue(post.call_args.kwargs["json"]["disable_web_page_preview"])

    def test_promotion_alert_contains_discount_commission_sales_and_coupon(self):
        with (
            patch.object(notifications, "_config", return_value=("token", "chat")),
            patch.object(notifications, "_post_telegram", return_value=True) as post,
        ):
            result = notifications.send_telegram_alert(
                {
                    "title": "Oferta",
                    "price": 12,
                    "score": 85,
                    "platform": "AliExpress",
                    "category": "accesorios",
                    "discount": 40,
                    "commission_rate": 5,
                    "sales_estimate": 1200,
                    "promo_code": "SAVE10",
                    "url": "https://s.click.aliexpress.com/e/abc123",
                }
            )

        message = post.call_args.args[2]["text"]
        self.assertTrue(result)
        self.assertIn("Descuento:</b> 40%", message)
        self.assertIn("Comisión afiliada:</b> 5%", message)
        self.assertIn("Ventas últimos 30 días:</b> 1200", message)
        self.assertIn("<code>SAVE10</code>", message)
        self.assertTrue(post.call_args.args[2]["disable_web_page_preview"])


class SupportedMarketplaceTests(unittest.TestCase):
    def test_amazon_and_aliexpress_urls_are_supported(self):
        self.assertEqual(url_import.detect_platform("https://link.amazon/B06t7Yht8"), "amazon")
        self.assertEqual(url_import._external_id("https://www.amazon.com/gp/aw/d/B000000002", "amazon"), "B000000002")
        self.assertEqual(
            url_import.detect_platform("https://www.amazon.com/dp/B000000001"),
            "amazon",
        )
        self.assertEqual(
            url_import.detect_platform(
                "https://www.aliexpress.com/item/1005001234567890.html"
            ),
            "aliexpress",
        )
        self.assertEqual(url_import.detect_platform("https://a.aliexpress.com/_m0K2w0r"), "aliexpress")

    def test_manual_import_accepts_full_catalog_categories(self):
        product = url_import.import_url(
            "https://www.aliexpress.com/item/1005001234567890.html",
            "tecnologia",
        )
        self.assertEqual(product["category"], "tecnologia")
        self.assertEqual(product["source_metadata"]["category_source"], "user")

    def test_mercadolibre_urls_are_rejected(self):
        with self.assertRaises(ValueError):
            url_import.detect_platform("https://www.mercadolibre.com.co/item")



    def test_buscar_discovers_marketplaces_when_catalog_has_no_match(self):
        send = MagicMock(return_value=True)
        with (
            patch.object(telegram_alert, "_search_products", return_value=[]),
            patch("marketplace_search.search_and_publish", return_value={"verified": 0, "found": 0, "pending_verification": 0}) as mp_search,
            patch.object(telegram_alert, "_search_external_candidates", return_value=[]),
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar auriculares"))
        mp_search.assert_called_once_with("auriculares", limit=int(os.getenv("CENTRAL_BOT_PUBLISH_LIMIT", "50")), category="tecnologia")

    def test_producto_command_is_alias_for_agregar(self):
        imported = (73, {"title": "Auriculares"}, 68.5)
        with (
            patch.object(telegram_alert, "_add_url", return_value=imported) as add_url,
            patch.object(telegram_alert, "_send_imported", return_value=True) as send_imported,
        ):
            self.assertTrue(telegram_alert._handle(
                "token", "chat", "/producto https://www.amazon.com/dp/B000000073"
            ))
        add_url.assert_called_once_with("https://www.amazon.com/dp/B000000073")
        self.assertEqual(send_imported.call_args.args[-1], "<b>Producto agregado</b>")

if __name__ == "__main__":
    unittest.main()
