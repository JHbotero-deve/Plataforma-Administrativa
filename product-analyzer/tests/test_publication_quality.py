import unittest
from unittest.mock import MagicMock, patch

import publications


class PublicationQualityTests(unittest.TestCase):
    def test_public_endpoint_hides_stale_incomplete_and_unverified_cards(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch.object(publications, "get_connection", return_value=connection):
            self.assertEqual(publications.list_publications(request=MagicMock(), limit=50), [])
        query = cursor.execute.call_args.args[0]
        self.assertIn("catalog_status", query)
        self.assertIn("missing_fields", query)
        self.assertIn("pc.sale_price > 0", query)
        self.assertIn("field_sources", query)
        self.assertNotIn("COALESCE(pc.profit_margin_pct, 0) > 0", query)
        connection.close.assert_called_once()

    def test_public_catalog_hides_commission_and_admin_view_receives_private_affiliate_metrics(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch.object(publications, "get_connection", return_value=connection):
            self.assertEqual(publications.list_publications(request=MagicMock(), limit=50), [])
        public_query = cursor.execute.call_args.args[0]
        self.assertIn("NULL::NUMERIC AS estimated_commission_cop", public_query)
        self.assertIn("NULL::NUMERIC AS commission_rate_pct", public_query)
        self.assertNotIn("p.source_metadata->>'estimated_commission_cop'", public_query)
        connection.close.assert_called_once()

        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with (
            patch.object(publications, "get_connection", return_value=connection),
            patch.object(publications, "require_admin"),
        ):
            self.assertEqual(publications.list_publications(request=MagicMock(), limit=50, include_unpublished=True), [])
        admin_query = cursor.execute.call_args.args[0]
        self.assertIn("p.source_metadata->>'estimated_commission_cop'", admin_query)
        self.assertIn("p.source_metadata->>'commission_rate_pct'", admin_query)
        self.assertIn("AliExpress Affiliate API", admin_query)
        connection.close.assert_called_once()

    def test_product_detail_uses_versioned_public_api_route(self):
        from pathlib import Path
        html = (Path(__file__).resolve().parents[1] / "frontend" / "producto.html").read_text(encoding="utf-8")
        self.assertIn('fetch("/api/v1/publications/product/"', html)
        self.assertNotIn('fetch("/api/publications/product/"', html)

    def test_admin_unpublished_view_can_still_inspect_stale_cards(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with (
            patch.object(publications, "get_connection", return_value=connection),
            patch.object(publications, "require_admin"),
        ):
            self.assertEqual(publications.list_publications(request=MagicMock(), limit=50, include_unpublished=True), [])
        query = cursor.execute.call_args.args[0]
        self.assertNotIn("catalog_status", query)
        self.assertNotIn("missing_fields", query)
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
