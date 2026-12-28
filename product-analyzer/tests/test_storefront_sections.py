import unittest
from pathlib import Path

from storefront_sections import PUBLIC_CARD_QUALITY_FILTER, normalize_target_count


class StorefrontSectionTests(unittest.TestCase):
    def test_catalog_page_shows_marketplace_products_and_verified_discount_details(self):
        html = (Path(__file__).resolve().parents[1] / "frontend" / "tienda.html").read_text(encoding="utf-8")
        self.assertIn("catálogo de ofertas", html.casefold())
        self.assertIn("Amazon", html)
        self.assertIn("AliExpress", html)
        self.assertIn('data-theme="light"', html)
        self.assertNotIn("theme-toggle", html)
        self.assertNotIn("discount(p)>=40", html)
        self.assertNotIn("images(p).length", html)
        self.assertIn("Ver detalles", html)
        self.assertIn("Información del producto", html)
        self.assertIn("image_gallery", html)
        self.assertIn("affiliate/click", html)
        self.assertNotIn("checkout", html.lower())
        self.assertNotIn("carrito", html.lower())

    def test_catalog_displays_product_images_lazily_and_supports_full_gallery(self):
        html = (Path(__file__).resolve().parents[1] / "frontend" / "tienda.html").read_text(encoding="utf-8")
        self.assertIn('loading="lazy"', html)
        self.assertIn("function showDetails(p)", html)
        self.assertIn("data-image", html)
        self.assertIn("mainImage", html)

    def test_public_card_filter_requires_verified_price_image_previous_price_and_discount(self):
        self.assertIn("p.is_active = TRUE", PUBLIC_CARD_QUALITY_FILTER)
        self.assertIn("field_sources'->>'previous_price' IN ('public_product_page', 'user')", PUBLIC_CARD_QUALITY_FILTER)
        self.assertIn("pc.sale_price = p.current_price", PUBLIC_CARD_QUALITY_FILTER)
        self.assertIn("ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) >= 40", PUBLIC_CARD_QUALITY_FILTER)
        self.assertIn("ROUND((p.previous_price - p.current_price) / p.previous_price * 100, 2) < 90", PUBLIC_CARD_QUALITY_FILTER)

    def test_target_count_accepts_only_integers_between_one_hundred_and_five_hundred(self):
        self.assertEqual(normalize_target_count(100), 100)
        self.assertEqual(normalize_target_count(500), 500)
        for value in (99, 501, 100.5, True, "100"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_target_count(value)


if __name__ == "__main__":
    unittest.main()
