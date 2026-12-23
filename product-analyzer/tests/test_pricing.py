import unittest
from unittest.mock import MagicMock

from pricing import build_customer_offer, publish_catalog_product, publish_discounted_offer


class CustomerOfferTests(unittest.TestCase):
    def test_builds_customer_price_with_forty_percent_discount(self):
        offer = build_customer_offer(50, 100)
        self.assertEqual(offer["sale_price"], 50.0)
        self.assertEqual(offer["reference_price"], 100.0)
        self.assertEqual(offer["discount_pct"], 50.0)
        self.assertEqual(offer["savings_amount"], 50.0)

    def test_rejects_offer_without_positive_margin(self):
        self.assertIsNone(build_customer_offer(70, 100))

    def test_rejects_missing_or_invalid_reference_price(self):
        self.assertIsNone(build_customer_offer(20, None))
        self.assertIsNone(build_customer_offer(20, 0))
        self.assertIsNone(build_customer_offer(float("nan"), 100))

    def test_publishes_offer_with_private_cost_and_margin(self):
        connection = MagicMock()
        product = {"current_price": 50, "previous_price": 100, "currency": "USD", "title": "Bolso", "image_url": "https://img.example/bolso.jpg", "product_url": "https://www.aliexpress.com/item/123.html"}
        offer = publish_discounted_offer(connection, 9, product, 82)
        query = connection.cursor.return_value.__enter__.return_value.execute.call_args
        self.assertIn("profit_margin_pct", query.args[0])
        self.assertEqual(query.args[1][6], 50.0)
        self.assertEqual(query.args[1][7:10], (82, "Oferta verificada · precio real en tienda", "#b6f23a"))
        self.assertEqual(offer["discount_pct"], 50.0)
        connection.commit.assert_called_once()

    def test_admin_exclusion_prevents_automatic_republication(self):
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value.fetchone.return_value = {
            "storefront_excluded": True
        }
        product = {"current_price": 50, "previous_price": 100, "title": "Bolso", "image_url": "https://img.example/bolso.jpg"}

        offer = publish_discounted_offer(connection, 10, product, 80)

        self.assertIsNone(offer)
        query = connection.cursor.return_value.__enter__.return_value.execute
        self.assertIn("SELECT storefront_excluded", query.call_args.args[0])
        self.assertEqual(query.call_count, 1)
        connection.commit.assert_not_called()

    def test_unpublishes_products_without_qualifying_margin(self):
        connection = MagicMock()
        offer = publish_discounted_offer(connection, 10, {"current_price": 70, "previous_price": 100, "title": "Bolso", "image_url": "https://img.example/bolso.jpg"})
        self.assertIsNone(offer)
        query = connection.cursor.return_value.__enter__.return_value.execute.call_args
        self.assertIn("is_published = FALSE", query.args[0])
        connection.commit.assert_called_once()


    def test_publishes_complete_catalog_product_at_source_price_without_fake_margin(self):
        connection = MagicMock()
        product = {
            "title": "Tenis deportivos",
            "current_price": 49.99,
            "previous_price": 100,
            "currency": "USD",
            "image_url": "https://images.example/tenis.jpg",
            "product_url": "https://www.amazon.com/dp/B012345678",
            "platform": "amazon",
            "source_metadata": {"field_sources": {"title": "public_product_page", "price": "public_product_page", "currency": "public_product_page", "image_url": "public_product_page", "previous_price": "public_product_page"}},
        }
        result = publish_catalog_product(connection, 11, product, 72)
        calls = connection.cursor.return_value.__enter__.return_value.execute.call_args_list
        insert = next(call for call in calls if "INSERT INTO published_cards" in call.args[0])
        self.assertEqual(insert.args[1][6], 49.99)
        self.assertIn("NULL,NULL,NULL", insert.args[0].replace(" ", ""))
        self.assertEqual(insert.args[1][7], 72)
        self.assertEqual(insert.args[1][8], "Descuento verificado · compra directa en el comercio")
        self.assertEqual(insert.args[1][9], "#b6f23a")
        self.assertEqual(result["publication_type"], "offer")
        connection.commit.assert_called_once()

    def test_does_not_publish_url_only_product_with_unverified_required_fields(self):
        connection = MagicMock()
        result = publish_catalog_product(connection, 15, {
            "title": "Auriculares inalámbricos",
            "current_price": 24.99,
            "currency": "USD",
            "image_url": "https://images.example/headphones.jpg",
            "product_url": "https://www.amazon.com/dp/B012345678",
            "platform": "amazon",
            "source_metadata": {
                "metadata_source": "url_only",
                "missing_fields": ["title", "price", "category", "image_url"],
            },
        })
        self.assertIsNone(result)
        connection.commit.assert_called_once()

    def test_does_not_publish_url_only_product_without_verified_field_sources(self):
        connection = MagicMock()
        result = publish_catalog_product(connection, 16, {
            "title": "Auriculares inalámbricos",
            "current_price": 24.99,
            "currency": "USD",
            "image_url": "https://images.example/headphones.jpg",
            "product_url": "https://www.amazon.com/dp/B012345678",
            "platform": "amazon",
            "source_metadata": {"metadata_source": "url_only", "missing_fields": []},
        })
        self.assertIsNone(result)
        connection.commit.assert_called_once()

    def test_does_not_publish_catalog_product_without_real_image_or_price(self):
        connection = MagicMock()
        result = publish_catalog_product(connection, 12, {
            "title": "Producto Amazon B012345678",
            "current_price": None,
            "image_url": None,
            "product_url": "https://www.amazon.com/dp/B012345678",
        })
        self.assertIsNone(result)
        connection.commit.assert_called_once()


    def test_does_not_publish_example_image_urls(self):
        connection = MagicMock()
        result = publish_catalog_product(connection, 13, {
            "title": "Auriculares inalámbricos",
            "current_price": 24.99,
            "currency": "USD",
            "image_url": "https://enlace-de-la-imagen.jpg",
            "product_url": "https://www.amazon.com/dp/B012345678",
        })
        self.assertIsNone(result)
        connection.commit.assert_called_once()


    def test_rejects_placeholder_title_and_image_without_blocking_manual_product_title(self):
        connection = MagicMock()
        result = publish_catalog_product(connection, 13, {
            "title": "Título real del producto",
            "current_price": 49.99,
            "currency": "USD",
            "image_url": "https://enlace-de-la-imagen.jpg",
            "product_url": "https://www.amazon.com/dp/B012345678",
        })
        self.assertIsNone(result)
        execute = connection.cursor.return_value.__enter__.return_value.execute
        self.assertGreaterEqual(execute.call_count, 1)

        connection = MagicMock()
        result = publish_catalog_product(connection, 14, {
            "title": "Producto manual",
            "current_price": 49.99,
            "previous_price": 100,
            "currency": "USD",
            "image_url": "https://images.example/manual.jpg",
            "product_url": "https://www.amazon.com/dp/B012345678",
            "platform": "amazon",
            "source_metadata": {"field_sources": {"title": "user", "price": "user", "currency": "user", "image_url": "user", "previous_price": "user"}},
        })
        self.assertEqual(result["publication_type"], "offer")

    def test_publishes_verified_listing_without_inventing_reference_discount(self):
        connection = MagicMock()
        result = publish_catalog_product(connection, 17, {
            "title": "Mouse inalámbrico",
            "current_price": 24.99,
            "currency": "USD",
            "image_url": "https://images.example/mouse.jpg",
            "product_url": "https://www.amazon.com/dp/B012345679",
            "platform": "amazon",
            "source_metadata": {"missing_fields": ["previous_price"]},
        }, 65)
        calls = connection.cursor.return_value.__enter__.return_value.execute.call_args_list
        insert = next(call for call in calls if "INSERT INTO published_cards" in call.args[0])
        self.assertEqual(result["publication_type"], "listing")
        self.assertEqual(result["discount_pct"], 0.0)
        self.assertEqual(insert.args[1][2], "Precio vigente · Amazon")
        self.assertEqual(insert.args[1][8], "Producto verificado · compra directa en el comercio")
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
