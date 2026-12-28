import contextlib
import io
import json
import os
import signal
import socket
import unittest
from unittest.mock import MagicMock, patch

from deploy import smoke


def response(status: int, data: object) -> MagicMock:
    reply = MagicMock()
    reply.__enter__.return_value = reply
    reply.status = status
    reply.read.return_value = json.dumps(data).encode()
    return reply


class SmokeTests(unittest.TestCase):
    def run_smoke(self, *replies, timeout="180", sleep_error=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        env = {"API_URL": "http://localhost:8000", "SMOKE_TIMEOUT": timeout}
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(smoke.http.client, "HTTPConnection") as connect,
            patch.object(smoke.time, "sleep") as sleep,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            connection = connect.return_value
            connection.getresponse.side_effect = replies
            sleep.side_effect = sleep_error
            status = smoke.main()
            return status, stdout.getvalue(), stderr.getvalue(), connection, sleep

    def test_submit_poll_and_validate_quotes(self):
        status, stdout, stderr, connection, sleep = self.run_smoke(
            response(202, {"job_id": "test-job"}),
            response(200, {"job_id": "test-job", "status": "queued"}),
            response(200, {"job_id": "test-job", "status": "queued"}),
            response(200, {"job_id": "test-job", "status": "running"}),
            response(200, {"job_id": "test-job", "status": "done"}),
            response(200, [{"text": "Test", "author": "Author", "tags": []}]),
        )
        self.assertEqual(status, 0)
        self.assertFalse(stderr)
        self.assertIn("Получено цитат: 1", stdout)
        self.assertRegex(stdout, r"\[\d+\.\d с\] Создание задания")
        self.assertIn("job_id=test-job", stdout)
        self.assertEqual(stdout.count("Статус задания: queued"), 1)
        self.assertIn("Статус задания: running", stdout)
        self.assertIn("Статус задания: done", stdout)
        requests = [call.args for call in connection.request.call_args_list]
        self.assertEqual(
            [(method, path) for method, path, *_ in requests],
            [
                ("POST", "/jobs"),
                ("GET", "/jobs/test-job"),
                ("GET", "/jobs/test-job"),
                ("GET", "/jobs/test-job"),
                ("GET", "/jobs/test-job"),
                ("GET", "/jobs/test-job/result"),
            ],
        )
        self.assertEqual(json.loads(requests[0][2]), {"url": smoke.QUOTES_URL})
        self.assertEqual(sleep.call_count, 3)

    def test_rejects_submission_with_wrong_status(self):
        status, _, error, connection, _ = self.run_smoke(response(200, {"job_id": "test"}))
        self.assertEqual(status, 1)
        self.assertIn("ожидался HTTP 202", error)
        self.assertEqual(connection.request.call_count, 1)

    def test_failed_job_does_not_fetch_result(self):
        status, stdout, error, connection, _ = self.run_smoke(
            response(202, {"job_id": "test"}),
            response(200, {
                "job_id": "test",
                "status": "failed",
                "error": "Служебные сведения из тела ответа",
            }),
        )
        self.assertEqual(status, 1)
        self.assertIn("Статус задания: failed", stdout)
        self.assertIn("GET /jobs/test", error)
        self.assertNotIn("Служебные сведения", stdout + error)
        self.assertEqual(connection.request.call_count, 2)

    def test_rejects_invalid_result(self):
        status, _, error, _, _ = self.run_smoke(
            response(202, {"job_id": "test"}),
            response(200, {"job_id": "test", "status": "done"}),
            response(200, [{"text": "", "author": "Author", "tags": []}]),
        )
        self.assertEqual(status, 1)
        self.assertIn("Некорректная структура цитаты", error)

    def test_requires_matching_job_id_in_status(self):
        status, _, error, connection, _ = self.run_smoke(
            response(202, {"job_id": "test"}),
            response(200, {"job_id": "other", "status": "done"}),
        )
        self.assertEqual(status, 1)
        self.assertIn("Идентификатор задания не совпадает", error)
        self.assertEqual(connection.request.call_count, 2)

    def test_rejects_nonfinite_timeout(self):
        status, _, error, connection, _ = self.run_smoke(timeout="nan")
        self.assertEqual(status, 1)
        self.assertIn("SMOKE_TIMEOUT", error)
        connection.request.assert_not_called()

    def test_deadline_includes_http_request(self):
        reply = response(202, {"job_id": "test"})
        reply.read.side_effect = lambda _: signal.raise_signal(signal.SIGALRM)
        status, stdout, error, connection, _ = self.run_smoke(reply)
        self.assertEqual(status, 1)
        self.assertIn("Создание задания (POST /jobs)", stdout)
        self.assertIn("Создание задания (POST /jobs)", error)
        self.assertIn("общий тайм-аут", error)
        self.assertEqual(connection.request.call_count, 1)
        connection.close.assert_called_once()

    def test_deadline_while_waiting_for_job_status(self):
        status, stdout, error, connection, _ = self.run_smoke(
            response(202, {"job_id": "test"}),
            response(200, {"job_id": "test", "status": "queued"}),
            sleep_error=lambda _: signal.raise_signal(signal.SIGALRM),
        )
        self.assertEqual(status, 1)
        self.assertIn("job_id=test", stdout)
        self.assertIn("Ожидание задания test, последний статус: queued", error)
        self.assertIn("общий тайм-аут", error)
        self.assertEqual(connection.request.call_count, 2)

    def test_deadline_while_fetching_result(self):
        reply = response(200, [])
        reply.read.side_effect = lambda _: signal.raise_signal(signal.SIGALRM)
        status, stdout, error, _, _ = self.run_smoke(
            response(202, {"job_id": "test"}),
            response(200, {"job_id": "test", "status": "done"}),
            reply,
        )
        self.assertEqual(status, 1)
        self.assertIn("Получение результата (GET /jobs/test/result)", stdout)
        self.assertIn("Получение результата (GET /jobs/test/result)", error)
        self.assertIn("общий тайм-аут", error)

    def test_network_errors_report_current_stage_without_details(self):
        for failure, message in (
            (socket.gaierror("https://test.invalid"), "DNS"),
            (TimeoutError("https://test.invalid"), "Тайм-аут сетевого соединения"),
        ):
            with self.subTest(message=message):
                status, stdout, error, _, _ = self.run_smoke(failure)
                self.assertEqual(status, 1)
                self.assertIn("POST /jobs", error)
                self.assertIn(message, error)
                self.assertNotIn("https://test.invalid", stdout + error)


if __name__ == "__main__":
    unittest.main()
