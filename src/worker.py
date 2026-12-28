"""Последовательно обрабатывает задания Redis Streams и сохраняет итог в Redis."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import redirect_stdout, suppress
from pathlib import Path
from uuid import uuid4

from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from jobs import FIXTURE_URL, connect_redis, validate_url
from redis_storage import GROUP, STREAM, JobStateError, acknowledge, finish_attempt, start_attempt
from storage import JOB_ID_PATTERN, validate_quotes

SCRAPE_TIMEOUT_SECONDS = 150
CHILD_TIMEOUT_SECONDS = SCRAPE_TIMEOUT_SECONDS + 5
# Запас покрывает запуск дочернего процесса и запись результата между командами Redis.
CLAIM_IDLE_MS = 180_000
MAX_ATTEMPTS = 3
REDIS_RETRY_SECONDS = 2
FAULT_EXIT_CODE = 42


def fail_at(phase: str, job_id: str) -> None:
    if os.environ.get("FAULT_PHASE") == phase and os.environ.get("FAULT_JOB_ID") == job_id:
        print(f"Сбой по сценарию {phase} для задания {job_id}", flush=True)
        os._exit(FAULT_EXIT_CODE)


def scrape_with_timeout(url: str) -> list:
    with subprocess.Popen(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--scrape", url],
        stdout=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            output, _ = process.communicate(timeout=SCRAPE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as error:
            raise TimeoutError("Превышено время сбора цитат") from error
        finally:
            if process.returncode is None:
                # Playwright и Chromium запускают собственные процессы.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
    if process.returncode:
        raise RuntimeError("Не удалось собрать цитаты")
    quotes = json.loads(output)
    validate_quotes(quotes)
    return quotes


def scrape_in_child(url: str) -> None:
    # Таймер продолжает работать, если родитель завершится до остановки группы процессов.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(CHILD_TIMEOUT_SECONDS)
    from scraper import scrape_quotes

    url = validate_url(url, allow_fixture=True)
    if url == FIXTURE_URL:
        url = (Path(__file__).resolve().parent / "fixtures" / "quotes.html").as_uri()
    with redirect_stdout(sys.stderr):
        quotes = scrape_quotes(url)
    print(json.dumps(quotes, ensure_ascii=False))


def process_job(client: Redis, message_id: str, fields: dict[str, str], source: str) -> None:
    job_id = fields.get("job_id", "")
    if not JOB_ID_PATTERN.fullmatch(job_id):
        acknowledge(client, message_id)
        print(f"В сообщении {message_id} отсутствует допустимый job_id", flush=True)
        return

    token = uuid4().hex
    try:
        url = start_attempt(client, job_id, token, MAX_ATTEMPTS)
    except JobStateError as error:
        print(f"Задание {job_id} осталось pending: {error}", flush=True)
        return
    if url is None:
        acknowledge(client, message_id)
        return

    fail_at("before-write", job_id)
    try:
        quotes = scrape_with_timeout(validate_url(url, allow_fixture=True))
        finished = finish_attempt(client, job_id, token, quotes=quotes)
    except (OSError, RuntimeError, ValueError) as error:
        if isinstance(error, TimeoutError):
            reason = str(error)
        else:
            reason = "Не удалось собрать или сохранить цитаты"
        print(f"Задание {job_id}: {error}", flush=True)
        finished = finish_attempt(client, job_id, token, error=reason)

    if finished:
        fail_at("after-write", job_id)
        acknowledge(client, message_id)
        print(f"job_id={job_id} message_id={message_id} source={source}", flush=True)


def stop_worker(_signum: int, _frame: object) -> None:
    raise SystemExit(0)


def consume(client: Redis, consumer: str) -> None:
    try:
        client.xgroup_create(STREAM, GROUP, id="0-0", mkstream=True)
    except ResponseError as error:
        if not str(error).startswith("BUSYGROUP"):
            raise

    claim_cursor = "0-0"
    while True:
        claim_cursor, claimed, _ = client.xautoclaim(
            STREAM, GROUP, consumer, CLAIM_IDLE_MS, start_id=claim_cursor, count=1
        )
        for message_id, fields in claimed:
            process_job(client, message_id, fields, "claimed")

        streams = client.xreadgroup(GROUP, consumer, {STREAM: ">"}, count=1, block=1_000)
        for _, messages in streams:
            for message_id, fields in messages:
                process_job(client, message_id, fields, "new")


def main() -> None:
    signal.signal(signal.SIGTERM, stop_worker)
    consumer = f"{socket.gethostname()}-{uuid4().hex}"
    client = connect_redis()
    while True:
        try:
            consume(client, consumer)
        except (RedisConnectionError, RedisTimeoutError):
            print("Redis временно недоступен. Повторяем подключение", flush=True)
        except ResponseError as error:
            if not str(error).startswith("NOGROUP"):
                raise
            print("Группа Redis отсутствует. Повторяем её создание", flush=True)
        time.sleep(REDIS_RETRY_SECONDS)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--scrape":
        scrape_in_child(sys.argv[2])
    else:
        main()
