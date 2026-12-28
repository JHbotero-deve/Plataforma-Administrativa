import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

from fastapi import HTTPException
import api


class PipelineCronTests(unittest.TestCase):
    def test_pipeline_schedule_is_registered_every_two_hours(self):
        config_path = Path(__file__).resolve().parents[2] / "vercel.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(
            config["schedules"]["catalog-pipeline"],
            {"schedule": "0 */2 * * *", "path": "/api/v1/pipeline/cron", "requestMethod": "GET"},
        )

    def test_cron_requires_configured_secret(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(HTTPException) as raised:
                api.pipeline_cron("")
        self.assertEqual(raised.exception.status_code, 503)

    def test_cron_rejects_invalid_secret(self):
        with patch.dict("os.environ", {"CRON_SECRET": "expected"}):
            with self.assertRaises(HTTPException) as raised:
                api.pipeline_cron("Bearer wrong")
        self.assertEqual(raised.exception.status_code, 401)

    def test_radar_cron_schedule_is_registered_every_two_hours(self):
        config_path = Path(__file__).resolve().parents[1] / "app" / "vercel.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertIn({"path": "/api/v1/radar/cron", "schedule": "0 */2 * * *"}, config["crons"])

    def test_radar_cron_requires_configured_secret(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(HTTPException) as raised:
                api.radar_cron("")
        self.assertEqual(raised.exception.status_code, 503)

    def test_radar_cron_rejects_invalid_secret(self):
        with patch.dict("os.environ", {"CRON_SECRET": "expected"}):
            with self.assertRaises(HTTPException) as raised:
                api.radar_cron("Bearer wrong")
        self.assertEqual(raised.exception.status_code, 401)

    def test_radar_cron_runs_discovery_after_secret_validation(self):
        result = {"amazon": {"status": "empty"}, "aliexpress": {"status": "empty"}}
        telegram = {"status": "no_pending", "sent": 0, "failed": 0, "pending": 0}
        with (
            patch.dict("os.environ", {"CRON_SECRET": "expected"}),
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=result) as discover,
            patch("marketplace_ingestion.notify_pending_telegram_products", return_value=telegram) as notify,
        ):
            response = api.radar_cron("Bearer expected")
        self.assertEqual(response, {"status": "ok", "results": result, "telegram": telegram})
        discover.assert_called_once_with(target_per_platform=50)
        notify.assert_called_once_with()

    def test_cron_runs_pipeline_after_secret_validation(self):
        with (
            patch.dict("os.environ", {"CRON_SECRET": "expected"}),
            patch("job_runner.run_job", return_value={"status": "completed"}) as run_job,
        ):
            result = api.pipeline_cron("Bearer expected")
        self.assertEqual(result, {"status": "completed"})
        run_job.assert_called_once_with("pipeline", include_result=True)


    def test_radar_cron_reports_partial_when_catalog_sync_fails(self):
        result = {
            "catalog_sync": {"status": "error", "errors": ["Neon: OperationalError"]},
            "amazon": {"status": "completed"},
            "aliexpress": {"status": "completed"},
        }
        telegram = {"status": "sent", "sent": 1, "failed": 0, "pending": 0}
        with (
            patch.dict("os.environ", {"CRON_SECRET": "expected"}),
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=result),
            patch("marketplace_ingestion.notify_pending_telegram_products", return_value=telegram),
        ):
            response = api.radar_cron("Bearer expected")
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["results"], result)


if __name__ == "__main__":
    unittest.main()
