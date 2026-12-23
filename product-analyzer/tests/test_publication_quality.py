from unittest.mock import MagicMock, patch
import unittest
import publications


class PublicationQualityTests(unittest.TestCase):
    def test_public_endpoint_returns_published_cards_without_quality_lock(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch.object(publications, "get_connection", return_value=connection):
            self.assertEqual(publications.list_publications(request=MagicMock(), limit=50), [])
        query = cursor.execute.call_args.args[0]
        self.assertIn("pc.is_published = TRUE", query)
