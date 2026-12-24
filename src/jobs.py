"""Отправляет задания и проверяет состояние Redis и опубликованный JSON."""

import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from redis import Redis

from storage import read_result, result_paths

STREAM = "jobs"
GROUP = "scrapers"
RESULTS_DIR = Path(os.environ.get("RESULTS_DIR", "/results"))
FIXTURE_URL = "file:///app/src/fixtures/quotes.html"


def connect_redis() -> Redis:
    return Redis.from_url(
        os.environ.get("REDIS_URL", "redis://redis:6379/0"),
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=3,
    )


def validate_url(url: str) -> str:
    parsed = urlsplit(url)
    if url == FIXTURE_URL or (parsed.scheme in {"http", "https"} and parsed.hostname):
        return url
    raise ValueError("Укажите HTTP(S) URL или путь к встроенной фикстуре")


def send(client: Redis, job_id: str, url: str) -> None:
    result_paths(RESULTS_DIR, job_id)
    print(client.xadd(STREAM, {"job_id": job_id, "url": validate_url(url)}))


def snapshot(job_id: str) -> dict[str, int | str]:
    path, temporary_path = result_paths(RESULTS_DIR, job_id)
    content = read_result(path)
    if temporary_path.exists():
        raise ValueError(f"Остался временный файл {temporary_path.name}")
    return {
        "sha256": hashlib.sha256(content).hexdigest(),
        "mtime_ns": path.stat().st_mtime_ns,
    }


def verify(client: Redis, job_id: str, timeout: float) -> None:
    if timeout <= 0:
        raise ValueError("Тайм-аут проверки должен быть положительным")
    path, _ = result_paths(RESULTS_DIR, job_id)
    deadline = time.monotonic() + timeout
    last_error = "результат ещё не готов"
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            metadata = snapshot(job_id)
            with urlopen(f"http://nginx/{path.name}", timeout=min(3, remaining)) as response:
                http_sha256 = hashlib.sha256(response.read()).hexdigest()
            if http_sha256 != metadata["sha256"]:
                raise ValueError("Тело ответа Nginx отличается от локального JSON")
            if client.xpending(STREAM, GROUP)["pending"]:
                raise ValueError("В consumer group остались pending-сообщения")
        except (FileNotFoundError, URLError, TimeoutError, ValueError) as error:
            last_error = str(error)
            time.sleep(max(0, min(1, deadline - time.monotonic())))
        else:
            print(metadata["sha256"])
            return
    raise SystemExit(f"Проверка {job_id} завершилась по тайм-ауту: {last_error}")


def probe(client: Redis, job_id: str, message_id: str) -> None:
    path, temporary_path = result_paths(RESULTS_DIR, job_id)
    pending = client.xpending_range(STREAM, GROUP, message_id, message_id, count=1)
    print(json.dumps({
        "pending": pending,
        "exists": path.exists(),
        "temporary_exists": temporary_path.exists(),
        "matching_files": sorted(item.name for item in RESULTS_DIR.glob(f"*{job_id}*")),
        "result": snapshot(job_id) if path.exists() else None,
    }))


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
    if command.command == "send":
        send(client, command.job_id, command.url)
    elif command.command == "verify":
        verify(client, command.job_id, command.timeout)
    else:
        probe(client, command.job_id, command.message_id)


if __name__ == "__main__":
    main()
