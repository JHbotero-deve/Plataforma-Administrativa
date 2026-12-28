from unittest.mock import MagicMock, patch
import unittest
import publications


class PublicationQualityTests(unittest.TestCase):
    def test_public_endpoint_requires_verified_discount_and_prioritizes_recent_publications(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch.object(publications, "get_connection", return_value=connection):
            self.assertEqual(publications.list_publications(request=MagicMock(), limit=50), [])
        query = cursor.execute.call_args.args[0]
        self.assertIn("pc.is_published = TRUE", query)
        self.assertIn("p.is_active = TRUE", query)
        self.assertIn("field_sources'->>'previous_price' IN", query)
        self.assertIn("pc.sale_price = p.current_price", query)
        self.assertIn("ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) > 40", query)
        self.assertIn("pc.sort_order ASC, pc.published_at DESC", query)
