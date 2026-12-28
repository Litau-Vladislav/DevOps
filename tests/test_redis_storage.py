import json
import os
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import redis_storage as storage

URL = "https://quotes.toscrape.com/scroll"
QUOTES = [{"text": "Цитата", "author": "Автор", "tags": []}]


class RedisStorageTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()

    def test_create_sends_stream_and_hash_as_keys(self):
        self.client.eval.return_value = 1
        storage.create_job(self.client, "abc", URL)

        self.client.eval.assert_called_once_with(
            storage._CREATE_JOB, 2, "job:abc", "jobs", "abc", URL
        )

    def test_create_rejects_duplicate_identifier(self):
        self.client.eval.return_value = 0

        with self.assertRaises(ValueError):
            storage.create_job(self.client, "abc", URL)

    def test_invalid_identifier_and_attempt_arguments_do_not_reach_redis(self):
        with self.assertRaises(ValueError):
            storage.create_job(self.client, "abc/def", URL)
        with self.assertRaises(ValueError):
            storage.start_attempt(self.client, "abc", "token", 0)
        with self.assertRaises(ValueError):
            storage.finish_attempt(self.client, "abc", "token", retry=True, quotes=QUOTES)
        with self.assertRaises(ValueError):
            storage.finish_attempt(self.client, "abc", "token", error=" ")

        self.assertEqual(self.client.mock_calls, [])

    def test_status_exposes_error_only_on_failure(self):
        self.client.hmget.side_effect = [(None, None), ("queued", "Повтор"), ("failed", "Ошибка")]

        self.assertIsNone(storage.get_job_status(self.client, "abc"))
        self.assertEqual(storage.get_job_status(self.client, "abc"), {"job_id": "abc", "status": "queued"})
        self.assertEqual(
            storage.get_job_status(self.client, "abc"),
            {"job_id": "abc", "status": "failed", "error": "Ошибка"},
        )

    def test_result_is_decoded_from_json(self):
        self.client.hget.side_effect = [None, json.dumps(QUOTES)]

        self.assertIsNone(storage.get_job_result(self.client, "abc"))
        self.assertEqual(storage.get_job_result(self.client, "abc"), QUOTES)

    def test_start_passes_attempt_limit_and_final_ttl(self):
        self.client.eval.return_value = URL

        self.assertEqual(storage.start_attempt(self.client, "abc", "token", 2), URL)
        self.client.eval.assert_called_once_with(
            storage._START_ATTEMPT, 1, "job:abc", "token", 2, 86_400,
            "Исчерпан лимит попыток обработки задания",
        )

    def test_start_distinguishes_corruption_from_final_or_expired_job(self):
        self.client.eval.side_effect = [-1, None]

        with self.assertRaises(storage.JobStateError):
            storage.start_attempt(self.client, "abc", "token", 3)
        self.assertIsNone(storage.start_attempt(self.client, "abc", "token", 3))

    def test_finish_passes_one_complete_result_and_propagates_stale_token(self):
        self.client.eval.return_value = 0

        self.assertFalse(storage.finish_attempt(self.client, "abc", "old", quotes=QUOTES))
        script, key_count, key, token, status, value, ttl = self.client.eval.call_args.args
        self.assertEqual(
            (script, key_count, key, token, status, ttl),
            (storage._FINISH_ATTEMPT, 1, "job:abc", "old", "done", 86_400),
        )
        self.assertEqual(json.loads(value), QUOTES)

    def test_size_limit_uses_encoded_bytes_and_checks_before_writing(self):
        quotes = [{"text": "я" * storage.MAX_RESULT_BYTES, "author": "Автор", "tags": []}]

        with self.assertRaisesRegex(ValueError, "допустимый размер"):
            storage.finish_attempt(self.client, "abc", "token", quotes=quotes)

        self.client.eval.assert_not_called()


@unittest.skipUnless(os.environ.get("TEST_LOCAL_REDIS") == "1", "Требуется локальная тестовая БД Redis")
class RedisStorageIntegrationTests(unittest.TestCase):
    def setUp(self):
        from redis import Redis

        self.client = Redis(
            host="127.0.0.1", port=6379, db=15, decode_responses=True,
            socket_connect_timeout=1, socket_timeout=1,
        )
        self.addCleanup(self.client.close)
        self.job_id = f"redis-test-{uuid4().hex}"
        self.stream = f"stream:{self.job_id}"
        patcher = patch.object(storage, "STREAM", self.stream)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lua_transitions_and_acknowledgment(self):
        job_key = f"job:{self.job_id}"
        redis_start, _ = self.client.time()
        storage.create_job(self.client, self.job_id, URL)
        queued_at, started_at, finished_at = self.client.hmget(
            job_key, ("created_at", "started_at", "finished_at")
        )
        self.assertGreaterEqual(int(queued_at), redis_start)
        self.assertIsNone(started_at)
        self.assertIsNone(finished_at)
        self.client.expire(self.stream, 60)
        with self.assertRaises(ValueError):
            storage.create_job(self.client, self.job_id, URL)
        self.client.xgroup_create(self.stream, storage.GROUP, id="0-0")
        [(unread_id, _)] = self.client.xrange(self.stream)
        storage.acknowledge(self.client, unread_id)
        self.assertEqual(self.client.xlen(self.stream), 1)
        [(_, [(message_id, fields)])] = self.client.xreadgroup(
            storage.GROUP, "first", {self.stream: ">"}, count=1
        )
        self.assertEqual(fields, {"job_id": self.job_id})
        self.assertEqual(storage.start_attempt(self.client, self.job_id, "old", 3), URL)
        started_at = self.client.hget(job_key, "started_at")
        self.assertGreaterEqual(int(started_at), int(queued_at))
        self.assertTrue(storage.finish_attempt(self.client, self.job_id, "old", error="Повтор", retry=True))
        self.assertEqual(self.client.xpending(self.stream, storage.GROUP)["pending"], 1)
        self.assertEqual(self.client.ttl(job_key), -1)
        self.assertIsNone(self.client.hget(job_key, "finished_at"))
        self.assertEqual(storage.start_attempt(self.client, self.job_id, "new", 3), URL)
        self.assertFalse(storage.finish_attempt(self.client, self.job_id, "old", error="Запоздал"))
        self.assertEqual(storage.start_attempt(self.client, self.job_id, "latest", 3), URL)
        self.assertEqual(self.client.hget(job_key, "started_at"), started_at)
        self.assertFalse(storage.finish_attempt(self.client, self.job_id, "new", error="Устарел"))
        self.assertTrue(storage.finish_attempt(self.client, self.job_id, "latest", quotes=QUOTES))
        self.assertIsNone(storage.start_attempt(self.client, self.job_id, "other", 3))
        self.assertFalse(storage.finish_attempt(self.client, self.job_id, "latest", error="Поздно"))
        self.assertEqual(storage.get_job_result(self.client, self.job_id), QUOTES)
        finished_at = int(self.client.hget(job_key, "finished_at"))
        self.assertGreaterEqual(finished_at, int(started_at))
        redis_end, _ = self.client.time()
        self.assertLessEqual(finished_at, redis_end)
        self.assertGreater(self.client.ttl(job_key), 86_395)
        self.assertEqual(self.client.xpending(self.stream, storage.GROUP)["pending"], 1)

        storage.acknowledge(self.client, message_id)
        storage.acknowledge(self.client, message_id)
        self.assertEqual(self.client.xpending(self.stream, storage.GROUP)["pending"], 0)
        self.assertEqual(self.client.xlen(self.stream), 0)

    def test_lua_exhausted_attempt_writes_failed_and_sets_ttl(self):
        storage.create_job(self.client, self.job_id, URL)
        self.client.expire(self.stream, 60)
        self.assertEqual(storage.start_attempt(self.client, self.job_id, "old", 1), URL)
        self.assertEqual(storage.start_attempt(self.client, self.job_id, "old", 1), URL)
        self.assertEqual(self.client.hget(f"job:{self.job_id}", "attempts"), "1")
        self.assertEqual(storage.get_job_status(self.client, self.job_id)["status"], "running")
        self.assertIsNone(storage.start_attempt(self.client, self.job_id, "new", 1))
        self.assertEqual(storage.get_job_status(self.client, self.job_id)["status"], "failed")
        self.assertIn("лимит", storage.get_job_status(self.client, self.job_id)["error"])
        self.assertIsNone(storage.get_job_result(self.client, self.job_id))
        self.assertIsNotNone(self.client.hget(f"job:{self.job_id}", "finished_at"))
        self.assertGreater(self.client.ttl(f"job:{self.job_id}"), 86_395)

    def test_lua_start_distinguishes_missing_key_from_corrupt_hash(self):
        job_key = f"job:{self.job_id}"
        self.assertIsNone(storage.start_attempt(self.client, self.job_id, "next", 2))
        self.client.hset(job_key, mapping={"status": "done"})
        self.client.expire(job_key, 60)
        with self.assertRaises(storage.JobStateError):
            storage.start_attempt(self.client, self.job_id, "next", 2)

    def test_lua_repeated_create_after_lost_reply_keeps_original_job(self):
        storage.create_job(self.client, self.job_id, URL)
        self.client.expire(self.stream, 60)
        with self.assertRaises(ValueError):
            storage.create_job(self.client, self.job_id, URL)
        with self.assertRaises(ValueError):
            storage.create_job(self.client, self.job_id, "https://example.com/")
        self.assertEqual(self.client.xlen(self.stream), 1)
        self.assertEqual(storage.start_attempt(self.client, self.job_id, "token", 1), URL)
        self.assertTrue(storage.finish_attempt(self.client, self.job_id, "token", quotes=QUOTES))

    def test_lua_xadd_error_removes_hash_and_propagates_error(self):
        from redis.exceptions import ResponseError

        self.client.set(self.stream, "не stream", ex=60)
        with self.assertRaisesRegex(ResponseError, "WRONGTYPE"):
            storage.create_job(self.client, self.job_id, URL)
        self.assertIsNone(storage.get_job_status(self.client, self.job_id))
        self.assertEqual(self.client.get(self.stream), "не stream")


if __name__ == "__main__":
    unittest.main()
