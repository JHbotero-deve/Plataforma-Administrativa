import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException, Response
from pydantic import ValidationError
from starlette.requests import Request


APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import admin_auth
import api
import publications
from publications import PublicationDraftPayload, PublicationOrderPayload, PublicationPayload


class AdminAuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "CENTRAL_AUTH_SECRET": "s" * 64,
            },
            clear=True,
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def request(self, method="GET", token=None, origin=None):
        headers = []
        if token:
            headers.append(
                (
                    b"cookie",
                    f"{admin_auth.ADMIN_COOKIE_NAME}={token}".encode(),
                )
            )
        if origin:
            headers.append((b"origin", origin.encode()))
        return Request(
            {
                "type": "http",
                "method": method,
                "scheme": "https",
                "path": "/api/v1/auth/session",
                "raw_path": b"/api/v1/auth/session",
                "query_string": b"",
                "headers": headers,
                "server": ("example.com", 443),
                "client": ("127.0.0.1", 1),
            }
        )

    def test_email_only_login_creates_a_verifiable_session(self):
        email = admin_auth.authenticate_admin(" JORGEBOTERO190@GMAIL.COM ")
        token = admin_auth.create_session_token(email)
        self.assertEqual(email, admin_auth.ADMIN_EMAIL)
        self.assertTrue(admin_auth.verify_session_token(token))

    def test_login_rejects_another_email(self):
        with self.assertRaises(HTTPException) as error:
            admin_auth.authenticate_admin("other@example.com")
        self.assertEqual(error.exception.status_code, 401)

    def test_login_endpoint_issues_a_session_without_password(self):
        response = Response()
        result = api.admin_login(api.AdminLoginRequest(email=admin_auth.ADMIN_EMAIL), response)
        self.assertEqual(result, {"authenticated": True})
        self.assertIn(admin_auth.ADMIN_COOKIE_NAME, response.headers["set-cookie"])

    def test_tampered_session_is_rejected(self):
        token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)
        payload, signature = token.split(".", 1)

        self.assertFalse(
            admin_auth.verify_session_token(payload + "." + "0" * len(signature))
        )

    def test_expired_session_is_rejected(self):
        with patch.object(admin_auth.time, "time", return_value=1000):
            token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)
        with patch.object(admin_auth.time, "time", return_value=1000 + admin_auth.SESSION_MAX_AGE):
            self.assertFalse(admin_auth.verify_session_token(token))

    def test_missing_auth_configuration_fails_closed(self):
        os.environ.pop("CENTRAL_AUTH_SECRET")

        with self.assertRaises(HTTPException) as error:
            admin_auth.authenticate_admin(admin_auth.ADMIN_EMAIL)

        self.assertEqual(error.exception.status_code, 503)

    def test_admin_dependency_accepts_a_valid_cookie(self):
        token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)

        self.assertEqual(
            admin_auth.require_admin(self.request(token=token)),
            admin_auth.ADMIN_EMAIL,
        )

    def test_admin_dependency_rejects_a_missing_cookie(self):
        request = self.request("GET")
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "true"}, clear=False):
            email = admin_auth.require_admin(request)
        self.assertEqual(email, admin_auth.ADMIN_EMAIL)
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "false"}, clear=False):
            with self.assertRaises(HTTPException) as error:
                admin_auth.require_admin(request)
        self.assertEqual(error.exception.status_code, 401)

    def test_mutation_requires_the_configured_origin(self):
        token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)
        request = self.request("POST", token=token)
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "true"}, clear=False):
            self.assertEqual(admin_auth.require_admin(request), admin_auth.ADMIN_EMAIL)
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "false"}, clear=False):
            with self.assertRaises(HTTPException) as error:
                admin_auth.require_admin(request)
        self.assertEqual(error.exception.status_code, 403)

    def test_mutation_accepts_the_store_origin(self):
        token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)

        self.assertEqual(
            admin_auth.require_admin(
                self.request(
                    method="PATCH",
                    token=token,
                    origin="https://central-7ykr.vercel.app",
                )
            ),
            admin_auth.ADMIN_EMAIL,
        )

    def test_mutation_rejects_unconfigured_vercel_subdomains(self):
        token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)
        request = self.request("POST", token=token, origin="https://evil-preview.vercel.app")
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "true"}, clear=False):
            self.assertEqual(admin_auth.require_admin(request), admin_auth.ADMIN_EMAIL)
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "false"}, clear=False):
            with self.assertRaises(HTTPException) as error:
                admin_auth.require_admin(request)
        self.assertEqual(error.exception.status_code, 403)

    def test_mutation_accepts_an_explicitly_configured_origin(self):
        token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)
        os.environ["ALLOWED_ORIGINS"] = "https://admin.example.com"

        self.assertEqual(
            admin_auth.require_admin(
                self.request(
                    method="PATCH",
                    token=token,
                    origin="https://admin.example.com",
                )
            ),
            admin_auth.ADMIN_EMAIL,
        )

    def test_mutation_rejects_origins_with_paths(self):
        token = admin_auth.create_session_token(admin_auth.ADMIN_EMAIL)
        request = self.request("POST", token=token, origin="https://central-7ykr.vercel.app/admin")
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "true"}, clear=False):
            self.assertEqual(admin_auth.require_admin(request), admin_auth.ADMIN_EMAIL)
        with patch.dict(os.environ, {"CENTRAL_ADMIN_OPEN_ACCESS": "false"}, clear=False):
            with self.assertRaises(HTTPException) as error:
                admin_auth.require_admin(request)
        self.assertEqual(error.exception.status_code, 403)

    def test_session_cookie_is_http_only_secure_and_same_site(self):
        response = Response()
        admin_auth.set_admin_cookie(response, admin_auth.ADMIN_EMAIL)
        cookie = response.headers["set-cookie"]

        self.assertIn("httponly", cookie.lower())
        self.assertIn("secure", cookie.lower())
        self.assertIn("samesite=strict", cookie.lower())
        self.assertIn("path=/api/v1", cookie.lower())

    def test_publication_draft_rejects_invalid_color_and_revision(self):
        with self.assertRaises(ValidationError):
            PublicationDraftPayload(accent="red")
        with self.assertRaises(ValidationError):
            PublicationDraftPayload(expected_revision=-1)

    def test_admin_mutations_require_a_session(self):
        guarded_routes = [
            *api.core_router.routes,
            *api.publication_router.routes,
        ]
        expected = {
            ("POST", "/products/import-url"),
            ("PATCH", "/products/{product_id}/images"),
            ("PATCH", "/products/{product_id}/model"),
            ("POST", "/publications"),
            ("PUT", "/publications/order"),
            ("PATCH", "/publications/{publication_id}"),
            ("PATCH", "/publications/{publication_id}/visibility"),
            ("DELETE", "/publications/{publication_id}"),
            ("POST", "/publications/{publication_id}/telegram"),
            ("PUT", "/publications/{publication_id}/draft"),
            ("DELETE", "/publications/{publication_id}/draft"),
        }
        protected = set()

        for route in guarded_routes:
            for method in route.methods or ():
                if any(
                    dependency.call is admin_auth.require_admin
                    for dependency in route.dependant.dependencies
                ):
                    protected.add((method, route.path))

        self.assertTrue(expected.issubset(protected))

    def test_internal_catalog_reads_require_admin_session(self):
        core_protected = set()
        for route in api.core_router.routes:
            if any(
                dependency.call is admin_auth.require_admin
                for dependency in route.dependant.dependencies
            ):
                core_protected.update((method, route.path) for method in route.methods or ())

        expected_core = {
            ("GET", "/pipeline/metrics"),
            ("GET", "/pipeline/summary"),
            ("GET", "/products"),
            ("GET", "/products/{product_id}"),
            ("GET", "/comparison"),
            ("GET", "/opportunities/top"),
            ("GET", "/affiliate/earnings"),
        }
        self.assertTrue(expected_core.issubset(core_protected))

    def test_publication_order_rejects_duplicate_ids(self):
        with self.assertRaises(HTTPException) as error:
            publications.reorder_publications(
                PublicationOrderPayload(publication_ids=[1, 1])
            )

        self.assertEqual(error.exception.status_code, 422)

    def test_publication_order_saves_an_exact_active_card_order(self):
        connection = MagicMock()
        cursor = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = [{"id": 8}, {"id": 4}]

        with patch("publications.get_connection", return_value=connection):
            result = publications.reorder_publications(
                PublicationOrderPayload(publication_ids=[4, 8])
            )

        self.assertEqual(result["publication_ids"], [4, 8])
        self.assertEqual(
            cursor.execute.call_args_list[1].args[1],
            (0, 4),
        )
        self.assertEqual(
            cursor.execute.call_args_list[2].args[1],
            (1, 8),
        )
        connection.commit.assert_called_once()

    def test_publication_order_rejects_stale_card_sets(self):
        connection = MagicMock()
        cursor = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = [{"id": 8}, {"id": 4}]

        with patch("publications.get_connection", return_value=connection):
            with self.assertRaises(HTTPException) as error:
                publications.reorder_publications(
                    PublicationOrderPayload(publication_ids=[4, 99])
                )

        self.assertEqual(error.exception.status_code, 409)
        connection.rollback.assert_called_once()



    def test_publication_payload_accepts_product_id_without_title(self):
        payload = PublicationPayload(product_id=10)
        self.assertEqual(payload.product_id, 10)
        self.assertIsNone(payload.title)
        self.assertTrue(payload.is_published)

    def test_admin_publish_accepts_product_id_only_and_uses_verified_catalog_data(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        metadata = {"missing_fields": [], "field_sources": {field: "user" for field in ("title", "price", "currency", "image_url", "category", "previous_price")}}
        product = {
            "id": 10, "title": "Producto verificado", "image_url": "https://images.example/product.jpg",
            "image_gallery": [], "product_url": "https://www.amazon.com/dp/B012345678",
            "affiliate_url": "https://www.amazon.com/dp/B012345678", "current_price": 60,
            "previous_price": 100, "currency": "COP", "source_metadata": metadata,
            "catalog_current": True, "platform": "amazon", "category": "tecnologia", "opportunity_score": 80,
        }
        cursor.fetchone.side_effect = [{"id": 10, **product}, {"id": 71}]
        with (
            patch("publications.get_connection", return_value=connection),
            patch("publications.publish_catalog_product", return_value={"sale_price": 60, "discount_pct": 40}),
        ):
            result = publications.publish_card(PublicationPayload(product_id=10))
        self.assertEqual(result, {"id": 71, "product_id": 10, "status": "published"})
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any("UPDATE products SET is_active = TRUE, storefront_excluded = FALSE" in statement for statement in statements))
        self.assertTrue(any("UPDATE published_cards" in statement and "is_published = %s" in statement for statement in statements))
        connection.commit.assert_called_once()

    def test_admin_publication_edit_accepts_form_without_product_id_or_title(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        metadata = {"missing_fields": [], "field_sources": {field: "user" for field in ("title", "price", "currency", "image_url", "category", "previous_price")}}
        current = {
            "product_id": 10, "card_title": "Producto verificado", "card_subtitle": "Antes",
            "card_footer": "Pie", "card_accent": "#b6f23a", "cost_price": None, "sale_price": 60,
            "title": "Producto verificado", "image_url": "https://images.example/product.jpg",
            "image_gallery": [], "product_url": "https://www.amazon.com/dp/B012345678",
            "affiliate_url": "https://www.amazon.com/dp/B012345678", "current_price": 60,
            "previous_price": 100, "currency": "COP", "source_metadata": metadata,
            "catalog_current": True, "platform": "amazon", "category": "tecnologia", "opportunity_score": 80,
        }
        cursor.fetchone.side_effect = [current, {"id": 71, "is_published": True}]
        payload = PublicationPayload(subtitle="Texto editado", footer="Nuevo pie", accent="#112233")
        with patch("publications.get_connection", return_value=connection):
            result = publications.update_publication(71, payload)
        self.assertEqual(result, {"id": 71, "is_published": True})
        update = next(call for call in cursor.execute.call_args_list if "UPDATE published_cards" in call.args[0])
        self.assertEqual(update.args[1][0], "Producto verificado")
        self.assertEqual(update.args[1][1], "Texto editado")
        self.assertEqual(update.args[1][8], "#112233")
        override_update = next(
            call for call in cursor.execute.call_args_list
            if "admin_card_overrides" in call.args[0]
        )
        self.assertIn('"subtitle": "Texto editado"', override_update.args[1][0])
        self.assertIn('"footer": "Nuevo pie"', override_update.args[1][0])
        connection.commit.assert_called_once()

    def test_retiring_a_publication_hides_it_without_deleting_the_card(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = {"product_id": 10}
        with patch("publications.get_connection", return_value=connection):
            result = publications.set_publication_visibility(71, publications.PublicationVisibilityPayload(is_published=False))
        self.assertEqual(result, {"id": 71, "is_published": False})
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any("UPDATE published_cards SET is_published = FALSE" in statement for statement in statements))
        self.assertTrue(any("UPDATE products SET storefront_excluded = TRUE" in statement for statement in statements))
        self.assertFalse(any("DELETE FROM published_cards" in statement for statement in statements))
        connection.commit.assert_called_once()

    def test_delete_publication_uses_only_the_publication_id_and_returns_404_when_missing(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        with patch("publications.get_connection", return_value=connection):
            with self.assertRaises(HTTPException) as error:
                publications.delete_publication(71)
        self.assertEqual(error.exception.status_code, 404)
        query = cursor.execute.call_args.args[0]
        self.assertIn("DELETE FROM published_cards WHERE id = %s", query)
        self.assertNotIn("OR product_id", query)
        connection.rollback.assert_called_once()

    def test_telegram_rejects_draft_publication(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        with (
            patch("publications.get_connection", return_value=connection),
            patch("publications.send_telegram_publication") as send,
        ):
            with self.assertRaises(HTTPException) as error:
                publications.publish_publication_telegram(71)
        self.assertEqual(error.exception.status_code, 409)
        send.assert_not_called()


    def test_telegram_revalidates_public_quality_before_sending(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = {
            "id": 71, "product_id": 10, "title": "Producto verificado",
            "subtitle": "40% OFF", "price_display": "$60 COP",
            "image_url": "https://images.example/product.jpg",
            "product_url": "https://www.amazon.com/dp/B012345678",
        }
        with (
            patch("publications.get_connection", return_value=connection),
            patch("publications.send_telegram_publication") as send,
        ):
            result = publications.publish_publication_telegram(71)
        self.assertEqual(result["status"], "sent")
        query = cursor.execute.call_args.args[0]
        self.assertIn("pc.is_published = TRUE", query)
        self.assertIn("p.is_active = TRUE", query)
        self.assertIn("catalog_status", query)
        self.assertIn("previous_price", query)
        send.assert_called_once()
        connection.close.assert_called_once()

    def test_admin_dashboard_actions_have_real_event_handlers(self):
        html = (APP_PATH.parent / "frontend" / "index.html").read_text(encoding="utf-8")
        actions = (
            ("data-publish-product", '[data-publish-product]'),
            ("data-toggle-publication", '[data-toggle-publication]'),
            ("data-delete-publication", '[data-delete-publication]'),
            ("data-catalog-delete", '[data-catalog-delete]'),
            ("data-move-publication", '[data-move-publication]'),
            ("data-publish-telegram", '[data-publish-telegram]'),
            ("data-edit-publication", '[data-edit-publication]'),
            ("data-close-editor", '[data-close-editor]'),
            ("data-save-section", '[data-save-section]'),
            ("data-edit-conversion", '[data-edit-conversion]'),
            ("data-conversion-form", '[data-conversion-form]'),
        )
        for markup, handler in actions:
            with self.subTest(action=markup):
                self.assertIn(markup, html)
                self.assertIn(handler, html)
        for control in ("reloadSections", "reloadAdminCatalog", "loadMoreAdminCatalog", "reloadAffiliate", "syncSources"):
            with self.subTest(control=control):
                self.assertIn('$("' + control + '")?.addEventListener', html)
        self.assertIn('const adminLogout = $("adminLogout")', html)
        self.assertIn("adminLogout.addEventListener", html)
        self.assertIn('class="pub-drag-handle" draggable="true"', html)
        for event_name in ("dragstart", "dragover", "drop", "dragend"):
            with self.subTest(drag_event=event_name):
                self.assertIn('document.addEventListener("' + event_name + '"', html)
        self.assertIn('href="#publicaciones">Administrar catálogo', html)
        self.assertNotIn('href="/publicaciones"', html)
        self.assertIn('get("/affiliate/earnings")', html)
        self.assertIn("Falta la procedencia de los datos del producto.", html)
        self.assertNotIn("syncOfflineQueue", html)

if __name__ == "__main__":
    unittest.main()
