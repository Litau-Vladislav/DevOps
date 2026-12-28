import contextlib
import io
import os
import unittest
from unittest.mock import patch

from deploy import render_deploy

TEST_KEY = "fixture-secret"
TEST_HOOK_URL = f"https://api.render.com/deploy/srv-example?key={TEST_KEY}"


class RenderDeployTests(unittest.TestCase):
    def run_deploy(self, hook_url, response_status=200, failure=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        env = {} if hook_url is None else {"RENDER_DEPLOY_HOOK_URL": hook_url}
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(render_deploy.http.client, "HTTPSConnection") as connect,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            connection = connect.return_value
            connection.getresponse.return_value.__enter__.return_value.status = response_status
            connection.request.side_effect = failure
            status = render_deploy.main()
            output = stdout.getvalue() + stderr.getvalue()
            self.assertNotIn(TEST_KEY, output)
            return status, output, connect, connection

    def test_post_starts_or_queues_deployment(self):
        for http_status, message in ((200, "запустил"), (202, "поставил развёртывание в очередь")):
            with self.subTest(http_status=http_status):
                status, output, connect, connection = self.run_deploy(TEST_HOOK_URL, http_status)
                self.assertEqual(status, 0)
                self.assertIn(message, output)
                connect.assert_called_once_with("api.render.com", timeout=30)
                connection.request.assert_called_once_with(
                    "POST", f"/deploy/srv-example?key={TEST_KEY}", body=b"",
                )
                connection.getresponse.return_value.__enter__.return_value.read.assert_not_called()

    def test_redirect_is_an_error_and_sends_only_one_request(self):
        status, output, connect, connection = self.run_deploy(TEST_HOOK_URL, 307)
        self.assertEqual(status, 1)
        self.assertIn("HTTP 307", output)
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(connection.request.call_count, 1)

    def test_errors_do_not_print_request_details(self):
        status, output, _, _ = self.run_deploy(TEST_HOOK_URL, failure=OSError(TEST_HOOK_URL))
        self.assertEqual(status, 1)
        self.assertIn("Не удалось получить ответ", output)

    def test_rejects_missing_hook_or_invalid_destinations(self):
        for hook_url in (
            None,
            TEST_HOOK_URL.replace("https", "http"),
            TEST_HOOK_URL.replace("api.render.com", "api.render.com.example.org"),
            TEST_HOOK_URL.replace("key=", "other="),
            f"{TEST_HOOK_URL}&key=second",
        ):
            with self.subTest(hook_url=hook_url):
                status, output, connect, _ = self.run_deploy(hook_url)
                self.assertEqual(status, 1)
                self.assertIn("RENDER_DEPLOY_HOOK_URL", output)
                connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
