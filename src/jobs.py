"""Создаёт задания и позволяет проверять их состояние в Redis."""

import argparse
import json
import math
import os
import time
from uuid import uuid4

from redis import Redis

from redis_storage import GROUP, STREAM, create_job, get_job_result, get_job_status
from storage import JOB_ID_PATTERN

PUBLIC_URL = "https://quotes.toscrape.com/scroll"
FIXTURE_URL = "file:///app/src/fixtures/quotes.html"


def connect_redis() -> Redis:
    return Redis.from_url(
        os.environ.get("REDIS_URL", "redis://redis:6379/0"),
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=5,
    )


def validate_url(url: str, *, allow_fixture: bool = False) -> str:
    if url in (PUBLIC_URL, PUBLIC_URL + "/"):
        return PUBLIC_URL
    if allow_fixture and url == FIXTURE_URL:
        return url
    raise ValueError(f"Допустимый URL: {PUBLIC_URL}")


def submit_job(client: Redis, url: str) -> str:
    """Создаёт задание для публичного запроса и возвращает его идентификатор."""
    url = validate_url(url)
    job_id = uuid4().hex
    create_job(client, job_id, url)
    return job_id


def validate_job_id(job_id: str) -> None:
    if not JOB_ID_PATTERN.fullmatch(job_id):
        raise ValueError("Недопустимый идентификатор задания")


def send(client: Redis, job_id: str, url: str) -> None:
    validate_job_id(job_id)
    create_job(client, job_id, validate_url(url, allow_fixture=True))
    print(job_id)


def verify(client: Redis, job_id: str, timeout: float) -> None:
    validate_job_id(job_id)
    if timeout <= 0 or not math.isfinite(timeout):
        raise ValueError("Тайм-аут проверки должен быть конечным положительным числом")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = get_job_status(client, job_id)
        if time.monotonic() >= deadline:
            break
        if state is None:
            raise SystemExit(f"Задание {job_id} отсутствует в Redis")
        if state["status"] == "failed":
            raise SystemExit(f"Задание {job_id} завершилось ошибкой: {state['error']}")
        if state["status"] == "done":
            result = get_job_result(client, job_id)
            if time.monotonic() >= deadline:
                break
            if result is None:
                raise SystemExit(f"Результат задания {job_id} отсутствует в Redis")
            output = json.dumps(result, ensure_ascii=False)
            if time.monotonic() >= deadline:
                break
            print(output)
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(1, remaining))
    raise SystemExit(f"Проверка задания {job_id} завершилась по тайм-ауту")


def probe(client: Redis, job_id: str, message_id: str) -> None:
    validate_job_id(job_id)
    print(json.dumps({
        "pending": client.xpending_range(STREAM, GROUP, message_id, message_id, count=1),
        "status": get_job_status(client, job_id),
        "result": get_job_result(client, job_id),
    }, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    send_parser = commands.add_parser("send")
    send_parser.add_argument("job_id")
    send_parser.add_argument("url")
    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("job_id")
    verify_parser.add_argument("timeout", type=float)
    probe_parser = commands.add_parser("probe")
    probe_parser.add_argument("job_id")
    probe_parser.add_argument("message_id")
    command = parser.parse_args()

    client = connect_redis()
    try:
        if command.command == "send":
            send(client, command.job_id, command.url)
        elif command.command == "verify":
            verify(client, command.job_id, command.timeout)
        else:
            probe(client, command.job_id, command.message_id)
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
