import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


def load_worker():
    redis = ModuleType("redis")
    redis.Redis = Mock
    redis_errors = ModuleType("redis.exceptions")
    redis_errors.ConnectionError = type("RedisConnectionError", (Exception,), {})
    redis_errors.ResponseError = type("ResponseError", (Exception,), {})
    redis_errors.TimeoutError = type("RedisTimeoutError", (Exception,), {})
    jobs = ModuleType("jobs")
    jobs.FIXTURE_URL = "file:///app/src/fixtures/quotes.html"
    jobs.connect_redis = Mock()
    jobs.validate_url = Mock(side_effect=lambda url, **_: url)
    redis_storage = ModuleType("redis_storage")
    redis_storage.STREAM = "jobs"
    redis_storage.GROUP = "scrapers"
    redis_storage.JobStateError = type("JobStateError", (RuntimeError,), {})
    redis_storage.start_attempt = Mock()
    redis_storage.finish_attempt = Mock()
    redis_storage.acknowledge = Mock()
    source = Path(__file__).resolve().parents[1] / "src/worker.py"
    spec = importlib.util.spec_from_file_location("worker_under_test", source)
    worker = importlib.util.module_from_spec(spec)
    with patch.dict(
        sys.modules, {
            "redis": redis,
            "redis.exceptions": redis_errors,
            "jobs": jobs,
            "redis_storage": redis_storage,
        },
    ):
        spec.loader.exec_module(worker)
    return worker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = load_worker()
        self.job_id = "fixture-01"
        self.message_id = "44-0"
        self.client = Mock()
        self.quotes = [{"text": "Quote", "author": "Author", "tags": []}]
        self.scrape = Mock(return_value=self.quotes)
        self.fields = {"job_id": self.job_id}
        self.worker.start_attempt.return_value = self.worker.FIXTURE_URL
        self.worker.finish_attempt.return_value = True
        self.worker.scrape_with_timeout = self.scrape

    def process(self, source="new"):
        self.worker.process_job(self.client, self.message_id, self.fields, source)

    def test_ack_after_result_is_committed(self):
        def acknowledge(client, message_id):
            token = self.worker.start_attempt.call_args.args[2]
            self.worker.finish_attempt.assert_called_once_with(
                self.client, self.job_id, token, quotes=self.quotes,
            )

        self.worker.acknowledge.side_effect = acknowledge
        self.process()
        self.scrape.assert_called_once_with(self.worker.FIXTURE_URL)
        self.worker.acknowledge.assert_called_once_with(self.client, self.message_id)

    def test_claimed_message_with_final_state_is_acknowledged_without_scrape(self):
        self.worker.start_attempt.return_value = None
        self.process("claimed")
        self.scrape.assert_not_called()
        self.worker.finish_attempt.assert_not_called()
        self.worker.acknowledge.assert_called_once_with(self.client, self.message_id)

    def test_stale_attempt_cannot_acknowledge(self):
        self.worker.finish_attempt.return_value = False
        self.process()
        self.worker.acknowledge.assert_not_called()

    def test_unavailable_storage_leaves_message_pending(self):
        self.worker.finish_attempt.side_effect = self.worker.RedisConnectionError
        with self.assertRaises(self.worker.RedisConnectionError):
            self.process()
        self.worker.acknowledge.assert_not_called()

    def test_scraper_timeout_is_committed_as_failed(self):
        self.scrape.side_effect = TimeoutError("Превышено время сбора цитат")
        self.process()
        token = self.worker.start_attempt.call_args.args[2]
        self.worker.finish_attempt.assert_called_once_with(
            self.client, self.job_id, token, error="Превышено время сбора цитат",
        )
        self.worker.acknowledge.assert_called_once_with(self.client, self.message_id)

    def test_invalid_result_is_committed_as_failed(self):
        self.worker.finish_attempt.side_effect = [ValueError("Результат слишком большой"), True]
        self.process()
        self.assertIn("error", self.worker.finish_attempt.call_args.kwargs)
        self.worker.acknowledge.assert_called_once_with(self.client, self.message_id)

    def test_missing_job_id_is_acknowledged(self):
        self.fields = {}
        self.process("claimed")
        self.worker.start_attempt.assert_not_called()
        self.worker.acknowledge.assert_called_once_with(self.client, self.message_id)

    def test_worker_prioritizes_pending_without_skipping_new_messages(self):
        stop = RuntimeError("конец теста")
        self.client.xautoclaim.side_effect = [
            ("99-0", [("44-0", self.fields)], []), stop,
        ]
        self.client.xreadgroup.return_value = [("jobs", [("45-0", self.fields)])]
        self.worker.process_job = Mock()

        with self.assertRaisesRegex(RuntimeError, str(stop)):
            self.worker.consume(self.client, "worker-test")

        self.client.xgroup_create.assert_called_once_with("jobs", "scrapers", id="0-0", mkstream=True)
        self.assertEqual(self.worker.process_job.call_args_list[0].args[1:], ("44-0", self.fields, "claimed"))
        self.assertEqual(self.worker.process_job.call_args_list[1].args[1:], ("45-0", self.fields, "new"))
        self.assertEqual(self.client.xautoclaim.call_args.kwargs["start_id"], "99-0")


    def test_corrupt_hash_leaves_message_pending(self):
        self.worker.start_attempt.side_effect = self.worker.JobStateError("Hash повреждён")
        self.process("claimed")
        self.scrape.assert_not_called()
        self.worker.acknowledge.assert_not_called()

    def test_worker_retries_group_creation_after_connection_failure(self):
        self.worker.connect_redis.return_value = self.client
        self.client.xgroup_create.side_effect = [self.worker.RedisConnectionError, None]
        self.client.xautoclaim.side_effect = RuntimeError("конец теста")
        with (
            patch.object(self.worker.signal, "signal"),
            patch.object(self.worker.time, "sleep") as sleep,
            self.assertRaisesRegex(RuntimeError, "конец теста"),
        ):
            self.worker.main()

        self.assertEqual(self.client.xgroup_create.call_count, 2)
        sleep.assert_called_once_with(self.worker.REDIS_RETRY_SECONDS)


class ScrapeTimeoutTests(unittest.TestCase):
    def test_child_sets_independent_alarm_before_launching_scraper(self):
        worker = load_worker()
        scraper = ModuleType("scraper")
        with (
            patch.dict(sys.modules, {"scraper": scraper}),
            patch.object(worker.signal, "signal") as set_signal,
            patch.object(worker.signal, "alarm") as set_alarm,
            patch("builtins.print"),
        ):
            def scrape(_url):
                set_alarm.assert_called_once_with(worker.CHILD_TIMEOUT_SECONDS)
                return [{"text": "Quote", "author": "Author", "tags": []}]

            scraper.scrape_quotes = Mock(side_effect=scrape)
            worker.scrape_in_child(worker.FIXTURE_URL)

        set_signal.assert_called_once_with(worker.signal.SIGALRM, worker.signal.SIG_DFL)
        scraper.scrape_quotes.assert_called_once()

    def test_timeout_kills_and_reaps_process_group(self):
        worker = load_worker()
        process = Mock(pid=42, returncode=None)
        process.communicate.side_effect = subprocess.TimeoutExpired(
            "worker", worker.SCRAPE_TIMEOUT_SECONDS,
        )
        with (
            patch.object(worker.subprocess, "Popen") as popen,
            patch.object(worker.os, "killpg") as killpg,
            self.assertRaisesRegex(TimeoutError, "Превышено время"),
        ):
            popen.return_value.__enter__.return_value = process
            worker.scrape_with_timeout(worker.FIXTURE_URL)

        killpg.assert_called_once_with(42, worker.signal.SIGKILL)
        process.communicate.assert_called_once_with(timeout=worker.SCRAPE_TIMEOUT_SECONDS)
        process.wait.assert_called_once_with()
        self.assertTrue(popen.call_args.kwargs["start_new_session"])


if __name__ == "__main__":
    unittest.main()
