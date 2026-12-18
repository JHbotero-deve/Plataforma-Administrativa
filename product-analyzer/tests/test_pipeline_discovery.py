import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

APP_PATH = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_PATH))

import main


class PipelineDiscoveryTests(unittest.TestCase):
    def test_pipeline_discovery_invokes_both_marketplaces(self):
        expected = {
            "amazon": {"received": 4, "verified_and_saved": 2, "pending_public_verification": 1, "status": "completed"},
            "aliexpress": {"received": 3, "verified_and_saved": 1, "pending_public_verification": 0, "status": "completed"},
        }
        with (
            patch.dict(os.environ, {"MARKETPLACE_DISCOVERY_TARGET_PER_PLATFORM": "8"}),
            patch("marketplace_ingestion.run_marketplace_ingestion", return_value=expected) as discover,
        ):
            result = main._run_marketplace_discovery()
        discover.assert_called_once_with(target_per_platform="8")
        self.assertEqual(result, expected)

    def test_discovery_failure_does_not_abort_pipeline_helper(self):
        with patch("marketplace_ingestion.run_marketplace_ingestion", side_effect=RuntimeError("provider unavailable")):
            self.assertEqual(main._run_marketplace_discovery(), {})


if __name__ == "__main__":
    unittest.main()
