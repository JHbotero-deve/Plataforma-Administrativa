import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import main


class WorkerPipelineTests(unittest.TestCase):
    def test_worker_continues_when_telegram_alert_fails(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [
            [],
            [{"category": "accesorios", "currency": "USD", "avg_price": 30}],
            [{"id": 7}],
            [{
                "id": 7,
                "title": "Producto real",
                "current_price": 20,
                "image_url": "https://img.example/1.jpg",
                "final_url": "https://www.amazon.com/dp/B000000001",
                "platform": "amazon",
                "previous_price": 40,
                "discount_pct": 50,
                "commission_cop": 1000,
                "opportunity_score": 85,
            }],
        ]
        cursor.fetchone.side_effect = [
            {"category": "accesorios", "currency": "USD"},
            (True,),
            {
                "title": "Producto real",
                "current_price": 20,
                "product_url": "https://www.amazon.com/dp/B000000001",
                "platform": "amazon",
            },
        ]

        with (
            patch.object(main, "get_connection", return_value=connection),
            patch.object(main, "expire_catalog") as expire,
            patch.object(main, "enrich_pending_products", return_value=0) as enrich,
            patch.object(main, "publish_catalog_product", return_value=None) as publish,
            patch.object(main, "publish_discounted_offer", return_value=None),
            patch.object(main, "score_product", return_value=80) as score,
            patch.object(main, "send_telegram_alert", side_effect=RuntimeError("Telegram unavailable")) as alert,
            patch.object(main, "creator_configured", return_value=False) as creator,
            patch("builtins.print") as output,
        ):
            main.run_pipeline()

        expire.assert_called_once()
        enrich.assert_called_once_with(connection, limit=80, max_workers=4)
        publish.assert_not_called()
        score.assert_called_once_with(connection, 7, 30.0)
        alert.assert_called_once()
        creator.assert_called_once()
        self.assertTrue(any("SELECT p.id" in call.args[0] for call in cursor.execute.call_args_list))
        self.assertTrue(any("telegram" in str(call.args[0]).lower() or "error" in str(call.args[0]).lower() or "ciclo" in str(call.args[0]).lower() for call in output.call_args_list))
        self.assertFalse(any("UPDATE products" in call.args[0] and "telegram_notified_at" in call.args[0] for call in cursor.execute.call_args_list))
        self.assertGreaterEqual(connection.close.call_count, 1)


if __name__ == "__main__":
    unittest.main()
