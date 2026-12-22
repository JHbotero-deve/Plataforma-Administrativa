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
        pipeline = MagicMock()
        with (
            patch.object(job_runner, "init_database") as initialize,
            patch.object(job_runner.psycopg2, "connect", return_value=connection),
            patch.object(job_runner, "_postgres_dsn", return_value="postgresql://direct"),
            patch.object(job_runner, "_resolve_pipeline_runner", return_value=pipeline) as resolve_pipeline,
        ):
            self.assertTrue(job_runner.run_job("pipeline"))
        initialize.assert_called_once_with(allow_pooled=False)
        resolve_pipeline.assert_called_once_with()
        cursor.execute.assert_any_call("SELECT pg_try_advisory_lock(%s)", (job_runner.LOCK_KEYS["pipeline"],))
        pipeline.assert_called_once_with()
        connection.close.assert_called_once()

    def test_include_result_returns_pipeline_summary(self):
        connection, _ = self._connection()
        summary = {"published": 4}
        pipeline = MagicMock(return_value=summary)
        with (
            patch.object(job_runner, "init_database") as initialize,
            patch.object(job_runner.psycopg2, "connect", return_value=connection),
            patch.object(job_runner, "_postgres_dsn", return_value="postgresql://direct"),
            patch.object(job_runner, "_resolve_pipeline_runner", return_value=pipeline),
        ):
            result = job_runner.run_job("pipeline", include_result=True)
        initialize.assert_called_once_with(allow_pooled=False)
        pipeline.assert_called_once_with()
        self.assertEqual(result, {"status": "completed", "result": summary})
        connection.close.assert_called_once()

    def test_duplicate_job_is_skipped(self):
        connection, _ = self._connection(acquired=False)
        with (
            patch.object(job_runner, "init_database") as initialize,
            patch.object(job_runner.psycopg2, "connect", return_value=connection),
            patch.object(job_runner, "_postgres_dsn", return_value="postgresql://direct"),
            patch.object(job_runner, "_resolve_pipeline_runner") as resolve_pipeline,
        ):
            self.assertFalse(job_runner.run_job("pipeline"))
        initialize.assert_called_once_with(allow_pooled=False)
        resolve_pipeline.assert_not_called()
        connection.close.assert_called_once()

    def test_unknown_job_is_rejected_before_database_access(self):
        with patch.object(job_runner, "init_database") as initialize:
            with self.assertRaisesRegex(ValueError, "Trabajo desconocido"):
                job_runner.run_job("notifications")
        initialize.assert_not_called()


if __name__ == "__main__":
    unittest.main()
