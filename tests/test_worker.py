import importlib.util
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import Mock, patch

from storage import read_result, result_paths, write_result


def load_worker():
    redis = ModuleType("redis")
    redis.Redis = Mock
    redis_errors = ModuleType("redis.exceptions")
    redis_errors.ResponseError = RuntimeError
    jobs = ModuleType("jobs")
    jobs.STREAM = "jobs"
    jobs.GROUP = "scrapers"
    jobs.connect_redis = Mock()
    jobs.validate_url = lambda url: url
    scraper = ModuleType("scraper")
    scraper.scrape_quotes = Mock()
    source = Path(__file__).resolve().parents[1] / "src/worker.py"
    spec = importlib.util.spec_from_file_location("worker_under_test", source)
    worker = importlib.util.module_from_spec(spec)
    with patch.dict(
        sys.modules, {"redis": redis, "redis.exceptions": redis_errors, "jobs": jobs, "scraper": scraper}
    ):
        spec.loader.exec_module(worker)
    return worker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.worker = load_worker()
        self.worker.RESULTS_DIR = Path(directory.name)
        self.job_id = "fixture-01"
        self.message_id = "44-0"
        self.client = Mock()
        self.client.xack.return_value = 1
        self.quotes = [{"text": "Quote", "author": "Author", "tags": []}]
        self.worker.scrape_quotes.return_value = self.quotes
        self.fields = {"job_id": self.job_id, "url": "file:///app/src/fixtures/quotes.html"}
        self.final, self.temporary = result_paths(self.worker.RESULTS_DIR, self.job_id)

    def test_ack_observes_a_complete_result(self):
        def ack(*_):
            self.assertTrue(read_result(self.final))
            self.assertFalse(self.temporary.exists())
            return 1

        self.client.xack.side_effect = ack
        self.worker.process_job(self.client, self.message_id, self.fields, "new")
        self.client.xack.assert_called_once_with("jobs", "scrapers", self.message_id)

    def test_claimed_message_preserves_the_valid_result(self):
        write_result(self.final, self.temporary, self.quotes)
        before = self.final.stat()
        self.worker.process_job(self.client, self.message_id, self.fields, "claimed")
        self.worker.scrape_quotes.assert_not_called()
        self.assertEqual(self.final.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.final.stat().st_ino, before.st_ino)
        self.client.xack.assert_called_once_with("jobs", "scrapers", self.message_id)

    def test_write_failure_leaves_message_pending(self):
        with patch.object(self.worker, "write_result", side_effect=OSError("disk full")):
            self.worker.handle_job(self.client, self.message_id, self.fields, "new")
        self.client.xack.assert_not_called()
        self.assertFalse(self.final.exists())


if __name__ == "__main__":
    unittest.main()
