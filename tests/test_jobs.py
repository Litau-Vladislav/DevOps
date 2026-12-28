import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch
from uuid import UUID


def load_jobs():
    redis = ModuleType("redis")
    redis.Redis = Mock
    storage = ModuleType("redis_storage")
    storage.STREAM = "jobs"
    storage.GROUP = "scrapers"
    storage.create_job = Mock()
    storage.get_job_status = Mock()
    storage.get_job_result = Mock()
    source = Path(__file__).resolve().parents[1] / "src/jobs.py"
    spec = importlib.util.spec_from_file_location("jobs_under_test", source)
    jobs = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"redis": redis, "redis_storage": storage}):
        spec.loader.exec_module(jobs)
    return jobs


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.jobs = load_jobs()
        self.client = Mock()

    def test_submit_creates_uuid_and_normalizes_trailing_slash(self):
        job_id = self.jobs.submit_job(self.client, self.jobs.PUBLIC_URL + "/")
        self.assertEqual(UUID(job_id).version, 4)
        self.jobs.create_job.assert_called_once_with(
            self.client, job_id, self.jobs.PUBLIC_URL,
        )

    def test_submit_rejects_noncanonical_urls_without_creating_job(self):
        for url in (
            self.jobs.FIXTURE_URL,
            "http://quotes.toscrape.com/scroll",
            "https://quotes.toscrape.com/",
            "https://quotes.toscrape.com/scroll?target=localhost",
            "https://quotes.toscrape.com/scroll#fragment",
            "https://quotes.toscrape.com@localhost/scroll",
            "https://quotes.toscrape.com:8443/scroll",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.jobs.submit_job(self.client, url)
        self.jobs.create_job.assert_not_called()

    def test_local_send_admits_built_in_fixture(self):
        with patch("builtins.print"):
            self.jobs.send(self.client, "fixture-01", self.jobs.FIXTURE_URL)
        self.jobs.create_job.assert_called_once_with(self.client, "fixture-01", self.jobs.FIXTURE_URL)

    def test_verify_exits_on_terminal_error(self):
        self.jobs.get_job_status.return_value = {"status": "failed", "error": "истёк тайм-аут"}
        with self.assertRaisesRegex(SystemExit, "истёк тайм-аут"):
            self.jobs.verify(self.client, "fixture-01", 2)
        self.jobs.get_job_result.assert_not_called()

    def test_verify_does_not_read_result_after_slow_status_response(self):
        self.jobs.get_job_status.return_value = {"status": "done"}
        with (
            patch.object(self.jobs.time, "monotonic", side_effect=[0, 0, 3]),
            self.assertRaisesRegex(SystemExit, "завершилась по тайм-ауту"),
        ):
            self.jobs.verify(self.client, "fixture-01", 2)
        self.jobs.get_job_result.assert_not_called()

    def test_verify_does_not_print_late_result(self):
        self.jobs.get_job_status.return_value = {"status": "done"}
        self.jobs.get_job_result.return_value = [{"text": "Quote", "author": "Author", "tags": []}]
        with (
            patch.object(self.jobs.time, "monotonic", side_effect=[0, 0, 1, 2]),
            patch("builtins.print") as print_result,
            self.assertRaisesRegex(SystemExit, "завершилась по тайм-ауту"),
        ):
            self.jobs.verify(self.client, "fixture-01", 2)
        print_result.assert_not_called()

    def test_verify_sleeps_only_for_time_left_after_redis_call(self):
        self.jobs.get_job_status.return_value = {"status": "running"}
        with (
            patch.object(self.jobs.time, "monotonic", side_effect=[0, 0, 1.5, 1.5, 2]),
            patch.object(self.jobs.time, "sleep") as sleep,
            self.assertRaisesRegex(SystemExit, "завершилась по тайм-ауту"),
        ):
            self.jobs.verify(self.client, "fixture-01", 2)
        sleep.assert_called_once_with(0.5)
