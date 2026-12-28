import json
import os
import unittest
from importlib.util import find_spec
from unittest.mock import Mock, patch

# Обычный make test работает также без установленных зависимостей uv.
if any(find_spec(module) is None for module in ("fastapi", "httpx", "redis")):
    raise unittest.SkipTest("Для тестов API нужны зависимости проекта и группы dev")

from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError

import api

URL = "https://quotes.toscrape.com/scroll"
ORIGIN = "https://litau-vladislav.github.io"
QUOTES = [{"text": "Цитата", "author": "Автор", "tags": []}]
INTERNAL_ERROR = "Внутренний адрес хранилища"


class ApiTests(unittest.TestCase):
    def setUp(self):
        frontend_origin = patch.dict(os.environ)
        frontend_origin.start()
        self.addCleanup(frontend_origin.stop)
        os.environ.pop("FRONTEND_ORIGIN", None)
        self.redis = Mock()
        connection = patch.object(api, "connect_redis", return_value=self.redis)
        self.connect_redis = connection.start()
        self.addCleanup(connection.stop)
        self.client = TestClient(api.create_app())
        self.addCleanup(self.client.close)

    def test_submit_returns_identifier_after_queue_write(self):
        self.redis.eval.return_value = 1

        response = self.client.post("/jobs", json={"url": URL + "/"})

        self.assertEqual(response.status_code, 202)
        job_id = response.json()["job_id"]
        self.assertRegex(job_id, r"^[0-9a-f]{32}$")
        self.assertEqual(response.json(), {"job_id": job_id})
        self.redis.eval.assert_called_once()
        self.assertEqual(self.redis.eval.call_args.args[1:], (2, f"job:{job_id}", "jobs", job_id, URL))
        self.redis.close.assert_called_once()

    def test_invalid_requests_are_rejected_without_leaking_input(self):
        for body in ({}, {"url": 42}, {"url": "https://example.test/private"}):
            with self.subTest(body=body):
                response = self.client.post("/jobs", json=body)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn("example.test", response.text)

        for endpoint in ("/jobs/bad.id", "/jobs/bad.id/result"):
            with self.subTest(endpoint=endpoint):
                response = self.client.get(endpoint)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn("bad.id", response.text)

        self.redis.eval.assert_not_called()
        self.redis.hmget.assert_not_called()

    def test_missing_job_returns_404(self):
        self.redis.hmget.return_value = (None, None)

        self.assertEqual(self.client.get("/jobs/example").status_code, 404)
        self.assertEqual(self.client.get("/jobs/example/result").status_code, 404)
        self.redis.hget.assert_not_called()

    def test_pending_and_failed_jobs_have_no_result(self):
        for status in ("queued", "running", "failed"):
            with self.subTest(status=status):
                self.redis.hmget.return_value = (status, INTERNAL_ERROR)
                response = self.client.get("/jobs/example")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], status)
                if status == "failed":
                    self.assertTrue(response.json()["error"])
                    self.assertNotIn(INTERNAL_ERROR, response.json()["error"])
                else:
                    self.assertNotIn("error", response.json())
                self.assertEqual(self.client.get("/jobs/example/result").status_code, 409)

        self.redis.hget.assert_not_called()

    def test_completed_job_returns_quotes_as_json(self):
        self.redis.hmget.return_value = ("done", None)
        self.redis.hget.return_value = json.dumps(QUOTES)

        status = self.client.get("/jobs/example")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json(), {"job_id": "example", "status": "done"})
        result = self.client.get("/jobs/example/result")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), QUOTES)

    def test_storage_connection_error_returns_503_without_details(self):
        self.redis.eval.side_effect = ConnectionError(INTERNAL_ERROR)
        self.redis.hmget.side_effect = ConnectionError(INTERNAL_ERROR)

        responses = (
            self.client.post("/jobs", json={"url": URL}),
            self.client.get("/jobs/example"),
            self.client.get("/jobs/example/result"),
        )
        for response in responses:
            with self.subTest(url=response.request.url):
                self.assertEqual(response.status_code, 503)
                self.assertNotIn(INTERNAL_ERROR, response.json()["detail"])

    def test_corrupt_result_returns_503(self):
        self.redis.hmget.return_value = ("done", None)

        for result in ("{", '{"text": "Цитата"}'):
            with self.subTest(result=result):
                self.redis.hget.return_value = result
                self.assertEqual(self.client.get("/jobs/example/result").status_code, 503)

    def test_health_does_not_connect_to_storage(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.connect_redis.assert_not_called()

    def test_cors_preflight_allows_default_origin(self):
        response = self.client.options(
            "/jobs",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["access-control-allow-origin"], ORIGIN)
        self.connect_redis.assert_not_called()

    def test_cors_custom_origin_replaces_default_origin(self):
        custom_origin = "https://frontend.example.test"
        with patch.dict(os.environ, {"FRONTEND_ORIGIN": custom_origin}):
            with TestClient(api.create_app()) as client:
                allowed = client.get("/health", headers={"Origin": custom_origin})
                rejected = client.get("/health", headers={"Origin": ORIGIN})

        self.assertEqual(allowed.headers["access-control-allow-origin"], custom_origin)
        self.assertNotIn("access-control-allow-origin", rejected.headers)
