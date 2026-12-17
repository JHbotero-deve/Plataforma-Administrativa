import unittest
from unittest.mock import call, patch

import vercel_worker


class VercelWorkerTests(unittest.TestCase):
    def tearDown(self):
        vercel_worker._stopping = False
        vercel_worker.schedule.clear()

    def test_worker_runs_pipeline_and_notifications_then_schedules_both(self):
        def stop_after_first_tick(_):
            vercel_worker._stopping = True

        with (
            patch.object(vercel_worker, "_wait_for_database"),
            patch.object(vercel_worker, "seed_catalog", return_value={"amazon": 1, "aliexpress": 2, "personal": 0}),
            patch.object(vercel_worker, "_run") as run,
            patch.object(vercel_worker.schedule, "every") as every,
            patch.object(vercel_worker.schedule, "run_pending"),
            patch.object(vercel_worker.time, "sleep", side_effect=stop_after_first_tick),
            patch("builtins.print"),
        ):
            vercel_worker.run_worker()

        run.assert_has_calls([call("pipeline"), call("notifications")])
        self.assertEqual(every.call_args_list, [call(15), call(1)])
        self.assertEqual(every.return_value.minutes.do.call_count, 2)

    def test_worker_retries_neon_until_initialization_succeeds(self):
        with (
            patch.object(vercel_worker, "init_database", side_effect=[RuntimeError("offline"), None]) as initialize,
            patch.object(vercel_worker.time, "sleep") as sleep,
            patch("builtins.print"),
        ):
            vercel_worker._wait_for_database()
        self.assertEqual(initialize.call_count, 2)
        sleep.assert_called_once_with(30)

    def test_job_failure_does_not_stop_worker(self):
        with patch.object(vercel_worker, "run_job", side_effect=RuntimeError("temporary")), patch("builtins.print") as log:
            vercel_worker._run("pipeline")
        log.assert_called_once()


if __name__ == "__main__":
    unittest.main()
