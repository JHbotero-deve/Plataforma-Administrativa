import unittest
from unittest.mock import MagicMock, patch

import job_runner


class JobRunnerTests(unittest.TestCase):
    def _connection(self, acquired=True):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (acquired,)
        return connection, cursor

    def test_pipeline_job_uses_advisory_lock_and_runs_once(self):
        connection, cursor = self._connection()
        with (
            patch.object(job_runner, "init_database") as initialize,
            patch.object(job_runner.psycopg2, "connect", return_value=connection),
            patch.object(job_runner, "_postgres_dsn", return_value="postgresql://direct"),
            patch.object(job_runner, "run_pipeline") as pipeline,
        ):
            self.assertTrue(job_runner.run_job("pipeline"))
        initialize.assert_called_once_with()
        cursor.execute.assert_any_call("SELECT pg_try_advisory_lock(%s)", (job_runner.LOCK_KEYS["pipeline"],))
        pipeline.assert_called_once_with()
        connection.close.assert_called_once()

    def test_duplicate_job_is_skipped(self):
        connection, _ = self._connection(acquired=False)
        with (
            patch.object(job_runner, "init_database"),
            patch.object(job_runner.psycopg2, "connect", return_value=connection),
            patch.object(job_runner, "_postgres_dsn", return_value="postgresql://direct"),
            patch.object(job_runner, "run_pipeline") as pipeline,
        ):
            self.assertFalse(job_runner.run_job("pipeline"))
        pipeline.assert_not_called()
        connection.close.assert_called_once()

    def test_notifications_job_dispatches_pending_records(self):
        connection, _ = self._connection()
        result = {"sent": 3, "failed": 1}
        with (
            patch.object(job_runner, "init_database"),
            patch.object(job_runner.psycopg2, "connect", return_value=connection),
            patch.object(job_runner, "_postgres_dsn", return_value="postgresql://direct"),
            patch.object(job_runner, "process_pending_notifications", return_value=result) as dispatch,
        ):
            self.assertTrue(job_runner.run_job("notifications"))
        dispatch.assert_called_once_with(limit=100)
        connection.close.assert_called_once()

    def test_discovery_job_uses_advisory_lock_and_minimum_discount(self):
        connection, cursor = self._connection()
        result = {"amazon": {"received": 3, "verified_and_saved": 1, "status": "completed"}, "aliexpress": {"received": 2, "verified_and_saved": 1, "status": "completed"}}
        with (
            patch.object(job_runner, "init_database"),
            patch.object(job_runner.psycopg2, "connect", return_value=connection),
            patch.object(job_runner, "_postgres_dsn", return_value="postgresql://direct"),
            patch.object(job_runner, "run_marketplace_ingestion", return_value=result) as discovery,
        ):
            self.assertTrue(job_runner.run_job("discovery"))
        cursor.execute.assert_any_call("SELECT pg_try_advisory_lock(%s)", (job_runner.LOCK_KEYS["discovery"],))
        discovery.assert_called_once_with(target_per_platform=8, min_discount_pct=40)
        connection.close.assert_called_once()

    def test_unknown_job_is_rejected_before_database_access(self):
        with patch.object(job_runner, "init_database") as initialize:
            with self.assertRaisesRegex(ValueError, "Trabajo desconocido"):
                job_runner.run_job("unknown")
        initialize.assert_not_called()


if __name__ == "__main__":
    unittest.main()
