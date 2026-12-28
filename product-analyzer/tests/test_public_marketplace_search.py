import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import public_marketplace_search


class PublicMarketplaceSearchTests(unittest.TestCase):
    def _feed(self, link, title="Producto de prueba - Amazon.com"):
        return f"<rss><channel><item><title>{title}</title><link>{link}</link></item></channel></rss>".encode()

    def test_amazon_search_returns_only_real_product_detail_urls(self):
        response = MagicMock()
        response.content = self._feed("https://www.amazon.com/dp/B000000001")
        response.raise_for_status.return_value = None
        with (
            patch.object(public_marketplace_search.requests, "get", return_value=response) as request,
            patch.object(public_marketplace_search, "_duckduckgo_search", return_value=[]),
            patch.object(public_marketplace_search, "_direct_search_fallback", return_value=[]),
        ):
            results = public_marketplace_search.search_public_marketplace("amazon", "auriculares", 2)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["external_id"], "B000000001")
        self.assertEqual(results[0]["source_metadata"]["discovery_source"], "bing_public_rss")
        self.assertEqual(request.call_args.kwargs["params"]["format"], "rss")

    def test_aliexpress_search_returns_item_page_without_api_credentials(self):
        response = MagicMock()
        response.content = self._feed("https://www.aliexpress.com/item/1005001234567890.html", "Audífonos - AliExpress")
        response.raise_for_status.return_value = None
        with (
            patch.object(public_marketplace_search.requests, "get", return_value=response),
            patch.object(public_marketplace_search, "_duckduckgo_search", return_value=[]),
            patch.object(public_marketplace_search, "_direct_search_fallback", return_value=[]),
        ):
            results = public_marketplace_search.search_public_marketplace("aliexpress", "audifonos", 2)
        self.assertEqual(results[0]["external_id"], "1005001234567890")
        self.assertEqual(results[0]["platform"], "aliexpress")

    def test_search_pages_and_non_marketplace_links_are_rejected(self):
        response = MagicMock()
        response.content = self._feed("https://www.amazon.com/s?k=auriculares")
        response.text = ""
        response.raise_for_status.return_value = None
        with patch.object(public_marketplace_search.requests, "get", return_value=response):
            self.assertEqual(public_marketplace_search.search_public_marketplace("amazon", "auriculares"), [])

    def test_invalid_feed_with_successful_empty_fallback_returns_empty(self):
        response = MagicMock()
        response.content = b"<rss>"
        response.text = ""
        response.raise_for_status.return_value = None
        with patch.object(public_marketplace_search.requests, "get", return_value=response):
            self.assertEqual(public_marketplace_search.search_public_marketplace("amazon", "auriculares"), [])

    def test_direct_search_http_failure_is_returned_to_ingestion(self):
        import requests
        response = MagicMock(ok=False, text="")
        response.raise_for_status.side_effect = requests.HTTPError("403 Client Error")
        with (
            patch.object(public_marketplace_search, "_fetch_rss_root", side_effect=requests.Timeout("RSS timeout")),
            patch.object(public_marketplace_search.requests, "get", return_value=response),
        ):
            with self.assertRaises(requests.HTTPError):
                public_marketplace_search.search_public_marketplace("amazon", "auriculares")

    def test_direct_search_challenge_page_is_not_reported_as_empty_results(self):
        import xml.etree.ElementTree as ET
        response = MagicMock(ok=True, text="Robot Check: verify you are human")
        with (
            patch.object(public_marketplace_search, "_fetch_rss_root", return_value=ET.fromstring("<rss><channel /></rss>")),
            patch.object(public_marketplace_search.requests, "get", return_value=response),
        ):
            with self.assertRaisesRegex(RuntimeError, "solicitó verificación"):
                public_marketplace_search.search_public_marketplace("amazon", "auriculares")


    def test_duckduckgo_public_results_are_used_when_bing_has_no_product_urls(self):
        import xml.etree.ElementTree as ET
        response = MagicMock(ok=True, text='<a class="result__a" href="https://www.amazon.com/dp/B000000003">Auriculares de prueba</a>')
        with (
            patch.object(public_marketplace_search, "_fetch_rss_root", return_value=ET.fromstring("<rss><channel /></rss>")),
            patch.object(public_marketplace_search.requests, "get", return_value=response),
        ):
            results = public_marketplace_search.search_public_marketplace("amazon", "auriculares", 2)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["external_id"], "B000000003")
        self.assertEqual(results[0]["source_metadata"]["discovery_source"], "duckduckgo_public_html")

    def test_duckduckgo_challenge_does_not_block_independent_marketplace_search(self):
        import xml.etree.ElementTree as ET
        response = MagicMock(ok=True, text='<div class="anomaly-modal">Verify you are human</div>')
        candidate = {
            "platform": "amazon",
            "external_id": "B000000004",
            "title": "Auriculares de prueba",
            "product_url": "https://www.amazon.com/dp/B000000004",
        }
        with (
            patch.object(public_marketplace_search, "_fetch_rss_root", return_value=ET.fromstring("<rss><channel /></rss>")),
            patch.object(public_marketplace_search.requests, "get", return_value=response),
            patch.object(public_marketplace_search, "_direct_search_fallback", return_value=[candidate]) as direct,
        ):
            results = public_marketplace_search.search_public_marketplace("amazon", "auriculares")
        self.assertEqual(results, [candidate])
        direct.assert_called_once_with("amazon", "auriculares", 2, set())

    def test_duckduckgo_challenge_with_empty_direct_results_returns_empty(self):
        import xml.etree.ElementTree as ET
        with (
            patch.object(public_marketplace_search, "_fetch_rss_root", return_value=ET.fromstring("<rss><channel /></rss>")),
            patch.object(public_marketplace_search, "_duckduckgo_search", side_effect=RuntimeError("El buscador público solicitó verificación; se omite sin intentar eludirla.")),
            patch.object(public_marketplace_search, "_direct_search_fallback", return_value=[]) as direct,
        ):
            results = public_marketplace_search.search_public_marketplace("amazon", "auriculares")
        self.assertEqual(results, [])
        direct.assert_called_once_with("amazon", "auriculares", 2, set())

    def test_marketplace_challenge_is_still_reported_without_bypass(self):
        import xml.etree.ElementTree as ET
        with (
            patch.object(public_marketplace_search, "_fetch_rss_root", return_value=ET.fromstring("<rss><channel /></rss>")),
            patch.object(public_marketplace_search, "_duckduckgo_search", side_effect=RuntimeError("El buscador público solicitó verificación; se omite sin intentar eludirla.")),
            patch.object(public_marketplace_search.requests, "get", return_value=MagicMock(ok=True, text="Robot Check: verify you are human")),
        ):
            with self.assertRaisesRegex(RuntimeError, "tienda solicitó verificación"):
                public_marketplace_search.search_public_marketplace("amazon", "auriculares")

    def test_search_falls_back_to_domain_query_when_path_query_has_no_results(self):
        empty = MagicMock()
        empty.content = b"<rss><channel /></rss>"
        empty.raise_for_status.return_value = None
        match = MagicMock()
        match.content = self._feed("https://www.amazon.com/dp/B000000002")
        match.raise_for_status.return_value = None
        with (
            patch.object(public_marketplace_search.requests, "get", side_effect=[empty, match]) as request,
            patch.object(public_marketplace_search, "_duckduckgo_search", return_value=[]),
            patch.object(public_marketplace_search, "_direct_search_fallback", return_value=[]),
        ):
            results = public_marketplace_search.search_public_marketplace("amazon", "audifonos", 2)
        self.assertEqual([item["external_id"] for item in results], ["B000000002"])
        self.assertEqual(request.call_count, 2)
        self.assertIn("site:amazon.com/dp", request.call_args_list[0].kwargs["params"]["q"])
        self.assertEqual(request.call_args_list[1].kwargs["params"]["q"], "site:amazon.com audifonos")

    def test_search_collects_multiple_valid_results_up_to_limit(self):
        feed = b"<rss><channel><item><title>Producto uno</title><link>https://www.aliexpress.com/item/1005001234567890.html</link></item><item><title>Producto dos</title><link>https://www.aliexpress.com/item/1005001234567891.html</link></item></channel></rss>"
        response = MagicMock()
        response.content = feed
        response.raise_for_status.return_value = None
        with (
            patch.object(public_marketplace_search.requests, "get", return_value=response),
            patch.object(public_marketplace_search, "_duckduckgo_search", return_value=[]),
            patch.object(public_marketplace_search, "_direct_search_fallback", return_value=[]),
        ):
            results = public_marketplace_search.search_public_marketplace("aliexpress", "audifonos", 2)
        self.assertEqual(len(results), 2)


if __name__ == "__main__":
    unittest.main()
