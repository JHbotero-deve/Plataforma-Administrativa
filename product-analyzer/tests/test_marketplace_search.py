import sys
import unittest
from unittest.mock import MagicMock, patch
from pathlib import Path

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import marketplace_search


class MarketplaceSearchTests(unittest.TestCase):
    def test_external_search_uses_official_marketplace_importer(self):
        imported = {
            "products": [{"id": 7, "verified": True}],
            "errors": [],
        }
        with patch.object(marketplace_search, "search_and_import", return_value=imported) as search:
            result = marketplace_search.search_and_publish("wireless headphones")
        search.assert_called_once_with("wireless headphones", limit=8, category="tecnologia")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["found"], 1)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["published"], 1)

    def test_pending_candidates_are_not_reported_as_published(self):
        pending = {
            "products": [{"verified": False}],
            "errors": [],
        }
        with patch.object(marketplace_search, "search_and_import", return_value=pending):
            result = marketplace_search.search_and_publish("auriculares")
        self.assertEqual(result["status"], "pending_verification")
        self.assertEqual(result["found"], 1)
        self.assertEqual(result["verified"], 0)
        self.assertEqual(result["published"], 0)

    def test_legacy_search_queue_is_not_processed_when_table_is_absent(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = {"tbl": None}
        with (
            patch.object(marketplace_search, "get_connection", return_value=connection),
            patch.object(marketplace_search, "search_and_publish") as search,
        ):
            self.assertEqual(marketplace_search.process_marketplace_search_requests(), 0)
        search.assert_not_called()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
