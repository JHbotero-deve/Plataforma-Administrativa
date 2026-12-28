import contextlib
import io
import os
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

    def test_alert_notifications_prefer_the_channel_destination(self):
        with patch.dict("os.environ", {
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "6008260829",
            "TELEGRAM_ALERT_CHAT_ID": "-1003890663047",
        }, clear=True):
            self.assertEqual(notifications._config(), ("token", "-1003890663047"))

    def test_run_bot_exits_when_polling_is_disabled(self):
        with (
            patch.dict("os.environ", {"ENABLE_TELEGRAM_POLLING": "false"}, clear=True),
            patch.object(telegram_alert.requests, "get") as get_updates,
            patch("builtins.print"),
        ):
            telegram_alert.run_bot()
        get_updates.assert_not_called()


class TelegramCommandTests(unittest.TestCase):
    def test_plain_aliexpress_message_preserves_the_title_before_short_url(self):
        message = (
            "He encontrado esto en AliExpress: DAREVIE Maillot de Ciclismo "
            "de manga larga para hombre y mujer, Jersey transpirable de talla pequeña "
            "con FPS 50 +, nivel de entrenamiento\n"
            "https://s.click.aliexpress.com/e/_mLyQD6R"
        )
        with (
            patch.object(telegram_alert, "_add_url", return_value=("SAVED", {"title": "DAREVIE"}, None)) as add,
            patch.object(telegram_alert, "_send_imported", return_value=True) as send_imported,
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", message))
        add.assert_called_once_with(
            "https://s.click.aliexpress.com/e/_mLyQD6R",
            title="DAREVIE Maillot de Ciclismo de manga larga para hombre y mujer, Jersey transpirable de talla pequeña con FPS 50 +, nivel de entrenamiento",
        )
        send_imported.assert_called_once()

    def test_add_without_arguments_returns_usage(self):
        send = MagicMock(return_value=True)
        with patch.object(telegram_alert, "_send", send):
            self.assertTrue(telegram_alert._handle("token", "chat", "/agregar"))
        self.assertIn("/agregar URL", send.call_args.args[2])

    def test_rellenar_runs_public_discovery_for_both_marketplaces(self):
        send = MagicMock(return_value=True)
        outcome = {
            "amazon": {"received": 1, "saved_to_radar": 1, "verified_and_saved": 1, "pending_public_verification": 0, "status": "completed"},
            "aliexpress": {"received": 0, "saved_to_radar": 0, "verified_and_saved": 0, "pending_public_verification": 0, "status": "error", "errors": ["tecnologia: HTTPError: HTTP 403"]},
        }
        with (
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=outcome) as discover,
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/rellenar"))
        discover.assert_called_once_with(target_per_platform=int(os.getenv("CENTRAL_REFILL_TARGET", "50")), categories=None)
        message = send.call_args.args[2]
        self.assertIn("Amazon: encontrados 1, nuevos en Radar 0", message)
        self.assertIn("AliExpress: encontrados 0, nuevos en Radar 0", message)
        self.assertIn("HTTPError: HTTP 403", message)

    def test_rellenar_rejects_categories_without_a_public_query(self):
        send = MagicMock(return_value=True)
        with (
            patch("marketplace_ingestion.run_marketplace_ingestion") as discover,
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/rellenar otros"))
        discover.assert_not_called()
        self.assertIn("Categoría no disponible", send.call_args.args[2])

    def test_search_uses_live_discovery_without_reading_catalog_as_source(self):
        with patch.object(telegram_alert, "_search_and_publish", return_value=True) as discover:
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar auriculares"))
        discover.assert_called_once_with("token", "chat", "auriculares", platforms=("amazon", "aliexpress"))

    def test_search_command_calls_live_marketplace_discovery(self):
        with patch.object(telegram_alert, "_search_and_publish", return_value=True) as discover:
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar teclado"))
        discover.assert_called_once_with("token", "chat", "teclado", platforms=("amazon", "aliexpress"))

    def test_search_without_term_returns_usage(self):
        send = MagicMock(return_value=True)
        with (
            patch.object(telegram_alert, "_search_products") as search,
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar"))
        search.assert_not_called()
        self.assertEqual(send.call_args.args[2], "Uso: /buscar término")

    def test_discover_command_uses_explicit_category_and_query(self):
        with patch.object(telegram_alert, "_search_and_publish", return_value=True) as discover:
            self.assertTrue(telegram_alert._handle("token", "chat", "/descubrir calzado|tenis"))
        discover.assert_called_once_with("token", "chat", "calzado|tenis", platforms=("amazon", "aliexpress"))

    def test_discover_category_uses_multi_query_marketplace_ingestion(self):
        send = MagicMock(return_value=True)
        outcome = {
            "amazon": {"received": 3, "saved_to_radar": 3, "newly_discovered": 2, "updated": 1, "verified_and_saved": 1, "pending_public_verification": 1, "status": "partial", "products": []},
            "aliexpress": {"received": 2, "saved_to_radar": 2, "newly_discovered": 2, "updated": 0, "verified_and_saved": 0, "pending_public_verification": 2, "status": "pending_verification", "products": []},
        }
        with (
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=outcome) as discover,
            patch.object(telegram_alert, "_send", send),
            patch.object(telegram_alert, "_search_and_publish") as single_query,
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/descubrir hogar"))
        discover.assert_called_once_with(target_per_platform=int(os.getenv("CENTRAL_REFILL_TARGET", "50")), categories=["hogar"])
        single_query.assert_not_called()
        self.assertIn("nuevos en Radar 2", send.call_args.args[2])
        self.assertIn("actualizados 1", send.call_args.args[2])

    def test_manual_url_import_never_publishes_to_store(self):
        product = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Auriculares",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 29.99,
            "previous_price": 60,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "category": "tecnologia",
            "status": "verified",
            "source_metadata": {"field_sources": {
                "title": "public_product_page",
                "price": "public_product_page",
                "previous_price": "public_product_page",
                "currency": "public_product_page",
                "image_url": "public_product_page",
                "category": "public_product_page",
            }},
        }
        with (
            patch.object(telegram_alert, "import_url", return_value=product),
            patch.object(telegram_alert, "enrich_product", return_value=product),
            patch.object(telegram_alert, "save_products", return_value=[{**product, "_new_discovery": True}]) as save,
        ):
            result, payload, score = telegram_alert._add_url(product["product_url"])
        self.assertEqual(result, "B000000001")
        self.assertEqual(payload["discovery_status"], "new")
        self.assertNotIn("_new_discovery", payload)
        self.assertIsNone(score)
        save.assert_called_once()

    def test_search_matches_radar_catalog(self):
        products = [{"title": "Zapato", "category": "calzado"}]
        with patch.object(telegram_alert, "get_radar_products", return_value=products) as search:
            result = telegram_alert._search_products("calzado", limit=10)
        self.assertEqual(result, products)
        search.assert_called_once_with(query="calzado", limit=10)

    def test_status_reads_radar_storage_not_neon(self):
        status = {
            "total": 15, "verified": 2, "pending": 13, "amazon": 12, "aliexpress": 3,
            "last_run": {"finished_at": "2026-12-23T18:00:00+00:00", "status": "pending_verification", "errors": ["amazon: HTTP 403"]},
        }
        send = MagicMock(return_value=True)
        with (
            patch.object(telegram_alert, "get_radar_status", return_value=status),
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/estado"))
        message = send.call_args.args[2]
        self.assertIn("Productos: 15 | Verificados: 2 | Pendientes: 13", message)
        self.assertIn("Amazon: 12 | AliExpress: 3", message)
        self.assertIn("amazon: HTTP 403", message)

    def test_top_runs_marketplace_discovery(self):
        with patch.object(telegram_alert, "_search_and_publish", return_value=True) as discover:
            self.assertTrue(telegram_alert._handle("token", "chat", "/top"))
        discover.assert_called_once_with("token", "chat", "best sellers", platforms=("amazon", "aliexpress"))

    def test_search_provider_errors_are_reported_instead_of_empty_results(self):
        send = MagicMock(return_value=True)
        with (
            patch("marketplace_ingestion.search_and_import", side_effect=RuntimeError("HTTP 403")),
            patch.object(telegram_alert, "_send", send),
        ):
            self.assertTrue(telegram_alert._search_and_publish("token", "chat", "teclado"))
        self.assertIn("No se pudo buscar en Amazon/AliExpress", send.call_args.args[2])

    def test_search_provider_errors_are_not_silenced_by_command_handler(self):
        with patch.object(telegram_alert, "_search_and_publish", return_value=True) as discover:
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar teclado"))
        discover.assert_called_once_with("token", "chat", "teclado", platforms=("amazon", "aliexpress"))

    def test_url_first_queue_does_not_guess_marketplace_currency(self):
        with patch.object(telegram_alert, "save_products", return_value=[]):
            amazon = telegram_alert._enqueue_url_first("https://www.amazon.com/dp/B000000001")
            aliexpress = telegram_alert._enqueue_url_first("https://www.aliexpress.com/item/1005001234567890.html")
        self.assertIsNone(amazon["currency"])
        self.assertIsNone(aliexpress["currency"])
        self.assertEqual(amazon["product_url"], "https://www.amazon.com/dp/B000000001")

    def test_add_accepts_a_plain_product_url_but_keeps_it_pending(self):
        product = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Producto",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": None,
        }
        with (
            patch.object(telegram_alert, "import_url", return_value=product) as import_mock,
            patch.object(telegram_alert, "enrich_product", return_value=product),
            patch.object(telegram_alert, "save_products", return_value=[product]) as save,
        ):
            result, payload, score = telegram_alert._add_url("https://www.amazon.com/dp/B000000001")
        self.assertEqual(result, "QUEUED")
        self.assertTrue(payload["queued"])
        self.assertEqual(payload["url"], "https://www.amazon.com/dp/B000000001")
        self.assertEqual(payload["product"], product)
        self.assertIsNone(score)
        self.assertIsNone(import_mock.call_args.kwargs["currency"])
        save.assert_called_once_with([product])

    def test_add_rejects_unsupported_marketplace_urls(self):
        with (
            patch.object(telegram_alert, "import_url") as import_mock,
            patch.object(telegram_alert, "save_products") as save,
        ):
            result, message, score = telegram_alert._add_url("https://www.mercadolibre.com.co/item")
        self.assertIsNone(result)
        self.assertIn("Amazon y AliExpress", message)
        self.assertIsNone(score)
        import_mock.assert_not_called()
        save.assert_not_called()

    def test_send_error_does_not_log_the_bot_token(self):
        token = "123456:example-secret"
        output = io.StringIO()
        with (
            patch.object(telegram_alert.requests, "post", side_effect=telegram_alert.requests.ConnectionError(f"https://api.telegram.org/bot{token}/sendMessage")),
            contextlib.redirect_stdout(output),
        ):
            self.assertFalse(telegram_alert._send(token, "chat", "mensaje"))
        self.assertNotIn(token, output.getvalue())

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
        self.assertIn("Precio: N/D", message)
        self.assertIn("Rating: N/D | Reseñas: N/D | Ventas: N/D", message)
        self.assertIn("Oportunidad: N/D/100", message)

    def test_price_is_hidden_when_currency_has_no_verified_source(self):
        message = telegram_alert._format_product({
            "title": "Producto",
            "price": 17,
            "currency": "COP",
            "source_metadata": {"field_sources": {"price": "public_product_page"}},
        })
        self.assertIn("Precio: N/D", message)
        self.assertIn("moneda verificada", message)

    def test_verified_metrics_are_displayed_only_with_field_provenance(self):
        message = telegram_alert._format_product({
            "title": "Auriculares",
            "price": 24.99,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "rating": 4.8,
            "reviews_count": 128,
            "sales_estimate": 450,
            "price_score": 70,
            "demand_score": 90,
            "trend_score": 60,
            "opportunity_score": 80,
            "price_history_points": 3,
            "source_metadata": {
                "field_sources": {
                    "price": "public_product_page",
                    "currency": "public_product_page",
                    "rating": "public_product_page",
                    "reviews_count": "public_product_page",
                    "sales_estimate": "user",
                },
            },
        })
        self.assertIn("Precio: $ 24.99 USD", message)
        self.assertIn("Rating: 4.8 | Reseñas: 128 | Ventas: 450", message)
        self.assertIn("demanda 90.0, tendencia 60.0", message)
        self.assertIn("Oportunidad: 80.0/100", message)

    def test_advertised_discount_is_not_presented_as_observed_price_drop(self):
        message = telegram_alert._format_product({
            "title": "Producto",
            "price": 50,
            "previous_price": 100,
            "currency": "USD",
            "advertised_discount_pct": 50,
            "image_url": "https://images.example/product.jpg",
            "source_metadata": {"field_sources": {
                "price": "public_product_page",
                "previous_price": "public_product_page",
                "currency": "public_product_page",
                "image_url": "public_product_page",
            }},
        })
        self.assertIn("Descuento anunciado por la tienda: -50.0%", message)
        self.assertNotIn("Descuento observado por Radar", message)
        self.assertIn("Oportunidad: N/D/100", message)

    def test_send_product_button_opens_original_marketplace_url(self):
        product = {"title": "Producto", "product_url": "https://www.amazon.com/dp/B000000001"}
        with (
            patch.object(telegram_alert, "_send", return_value=True) as send,
        ):
            self.assertTrue(telegram_alert._send_product("token", "chat", product))
        keyboard = send.call_args.kwargs["reply_markup"]
        self.assertEqual(keyboard["inline_keyboard"][0][0]["url"], product["product_url"])


class TelegramApiResponseTests(unittest.TestCase):
    def test_http_success_with_telegram_rejection_is_not_reported_as_sent(self):
        response = MagicMock(ok=True, status_code=200)
        response.json.return_value = {"ok": False, "description": "chat not found"}
        with patch.object(notifications.requests, "post", return_value=response):
            self.assertFalse(notifications._post_telegram("token", "sendMessage", {}, 5))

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


class SupportedMarketplaceTests(unittest.TestCase):
    def test_amazon_and_aliexpress_urls_are_supported(self):
        self.assertEqual(url_import.detect_platform("https://link.amazon/B06t7Yht8"), "amazon")
        self.assertEqual(url_import._external_id("https://www.amazon.com/gp/aw/d/B000000002", "amazon"), "B000000002")
        self.assertEqual(url_import.detect_platform("https://www.amazon.com/dp/B000000001"), "amazon")
        self.assertEqual(url_import.detect_platform("https://www.aliexpress.com/item/1005001234567890.html"), "aliexpress")
        self.assertEqual(url_import.detect_platform("https://a.aliexpress.com/_m0K2w0r"), "aliexpress")

    def test_manual_import_accepts_full_catalog_categories(self):
        product = url_import.import_url("https://www.aliexpress.com/item/1005001234567890.html", "tecnologia")
        self.assertEqual(product["category"], "tecnologia")
        self.assertEqual(product["source_metadata"]["category_source"], "user")

    def test_mercadolibre_urls_are_rejected(self):
        with self.assertRaises(ValueError):
            url_import.detect_platform("https://www.mercadolibre.com.co/item")

    def test_search_uses_live_public_marketplace_search(self):
        with (
            patch("marketplace_ingestion.search_and_import", return_value={"products": [], "verified": 0, "pending_verification": 0, "errors": []}) as search,
            patch.object(telegram_alert, "_send", return_value=True),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar auriculares"))
        search.assert_called_once_with(
            "auriculares",
            limit=int(os.getenv("CENTRAL_BOT_PUBLISH_LIMIT", "50")),
            category="accesorios",
            platforms=("amazon", "aliexpress"),
        )

    def test_producto_command_is_alias_for_agregar(self):
        imported = ("SAVED", {"title": "Auriculares"}, None)
        with (
            patch.object(telegram_alert, "_add_url", return_value=imported) as add_url,
            patch.object(telegram_alert, "_send_imported", return_value=True) as send_imported,
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/producto https://www.amazon.com/dp/B000000073"))
        add_url.assert_called_once_with("https://www.amazon.com/dp/B000000073")
        self.assertEqual(send_imported.call_args.args[-1], "<b>Producto existente actualizado en Radar</b>")

    def test_search_direct_asin_or_item_id_calls_add_url(self):
        imported = ("SAVED", {"title": "Zapatilla New Balance", "price": 49.96, "currency": "USD"}, None)
        with (
            patch.object(telegram_alert, "_search_products", return_value=[]),
            patch.object(telegram_alert, "_add_url", return_value=imported) as add_url,
            patch.object(telegram_alert, "_send_imported", return_value=True) as send_imported,
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/buscar B09H3P9MXL"))
        add_url.assert_called_once_with("https://www.amazon.com/dp/B09H3P9MXL")
        send_imported.assert_called_once_with("token", "chat", imported[0], imported[1], imported[2], "<b>Producto existente actualizado en Radar</b>")


    def test_discover_accepts_category_without_pipe(self):
        with (
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value={
                "amazon": {"products": [], "status": "empty"},
                "aliexpress": {"products": [], "status": "empty"},
            }) as discover,
            patch.object(telegram_alert, "_send", return_value=True),
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/descubrir hogar"))
        discover.assert_called_once_with(
            target_per_platform=int(os.getenv("CENTRAL_REFILL_TARGET", "50")),
            categories=["hogar"],
        )

    def test_discovery_commands_do_not_call_store_publication_endpoints(self):
        self.assertFalse(hasattr(telegram_alert, "_publish_to_store"))
        self.assertFalse(hasattr(__import__("marketplace_ingestion"), "_publish_products_to_store"))

    def test_add_without_url_never_attempts_import(self):
        with (
            patch.object(telegram_alert, "import_url") as import_url,
            patch.object(telegram_alert, "_send", return_value=True) as send,
        ):
            self.assertTrue(telegram_alert._handle("token", "chat", "/agregar"))
        import_url.assert_not_called()
        self.assertIn("Falta la URL", send.call_args.args[2])

    def test_discovery_notification_limit_does_not_limit_saved_products(self):
        eligible = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Auriculares",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 29.99,
            "previous_price": 60,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "category": "tecnologia",
            "status": "verified",
            "source_metadata": {"field_sources": {
                "title": "public_product_page",
                "price": "public_product_page",
                "previous_price": "public_product_page",
                "currency": "public_product_page",
                "image_url": "public_product_page",
                "category": "public_product_page",
            }},
        }
        amazon_products = [
            {**eligible, "external_id": f"B{index:09d}", "product_url": f"https://www.amazon.com/dp/B{index:09d}"}
            for index in range(12)
        ]
        aliexpress_products = [
            {
                **eligible,
                "platform": "aliexpress",
                "external_id": str(1005000000000000 + index),
                "product_url": f"https://www.aliexpress.com/item/{1005000000000000 + index}.html",
            }
            for index in range(12)
        ]
        outcome = {
            "amazon": {"received": 12, "newly_discovered": 12, "updated": 0, "verified_and_saved": 12, "pending_public_verification": 0, "products": amazon_products, "status": "completed", "errors": []},
            "aliexpress": {"received": 12, "newly_discovered": 12, "updated": 0, "verified_and_saved": 12, "pending_public_verification": 0, "products": aliexpress_products, "status": "completed", "errors": []},
        }
        with (
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=outcome) as discover,
            patch.object(telegram_alert, "_send", return_value=True),
            patch.object(telegram_alert, "_send_product", return_value=True) as send_product,
            patch.dict(os.environ, {"CENTRAL_BOT_DISCOVERY_NOTIFY_LIMIT": "8"}),
        ):
            self.assertTrue(telegram_alert._run_discovery("token", "chat"))
        discover.assert_called_once()
        self.assertEqual(sum(len(outcome[platform]["products"]) for platform in outcome), 24)
        self.assertEqual(send_product.call_count, 16)

    def test_discovery_notifies_only_complete_offers_above_40_percent(self):
        eligible = {
            "platform": "amazon",
            "external_id": "B000000001",
            "title": "Auriculares",
            "product_url": "https://www.amazon.com/dp/B000000001",
            "price": 29.99,
            "previous_price": 60,
            "currency": "USD",
            "image_url": "https://m.media-amazon.com/images/I/photo.jpg",
            "category": "tecnologia",
            "status": "verified",
            "source_metadata": {"field_sources": {
                "title": "public_product_page",
                "price": "public_product_page",
                "previous_price": "public_product_page",
                "currency": "public_product_page",
                "image_url": "public_product_page",
                "category": "public_product_page",
            }},
        }
        pending = {**eligible, "previous_price": None}
        outcome = {
            "amazon": {"received": 2, "products": [eligible, pending], "status": "partial"},
            "aliexpress": {"received": 0, "products": [], "status": "empty"},
        }
        with (
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=outcome),
            patch.object(telegram_alert, "_send", return_value=True),
            patch.object(telegram_alert, "_send_product", return_value=True) as send_product,
        ):
            self.assertTrue(telegram_alert._run_discovery("token", "chat"))
        send_product.assert_called_once_with("token", "chat", eligible)


if __name__ == "__main__":
    unittest.main()
