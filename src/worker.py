"""Последовательно обрабатывает задания Redis Streams."""

import os
import socket
from pathlib import Path

from redis import Redis
from redis.exceptions import ResponseError

from jobs import GROUP, STREAM, connect_redis, validate_url
from scraper import scrape_quotes
from storage import read_result, result_paths, sync_directory, write_result

RESULTS_DIR = Path(os.environ.get("RESULTS_DIR", "/results"))
CLAIM_IDLE_MS = 5_000
FAULT_EXIT_CODE = 42


def fail_at(phase: str, job_id: str) -> None:
    if os.environ.get("FAULT_PHASE") == phase and os.environ.get("FAULT_JOB_ID") == job_id:
        print(f"Сбой по сценарию {phase} для задания {job_id}", flush=True)
        os._exit(FAULT_EXIT_CODE)


def process_job(client: Redis, message_id: str, fields: dict[str, str], source: str) -> None:
    job_id = fields["job_id"]
    url = validate_url(fields["url"])
    path, temporary_path = result_paths(RESULTS_DIR, job_id)
    fail_at("before-write", job_id)
    try:
        read_result(path)
    except (FileNotFoundError, ValueError):
        write_result(path, temporary_path, scrape_quotes(url))
        outcome = "written"
    else:
        # Если предыдущий процесс успел заменить файл, повторно цитаты не собираем.
        temporary_path.unlink(missing_ok=True)
        sync_directory(path.parent)
        outcome = "reused"
    fail_at("after-write", job_id)
    if client.xack(STREAM, GROUP, message_id) != 1:
        raise RuntimeError(f"Не удалось подтвердить сообщение {message_id}")
    print(f"job_id={job_id} message_id={message_id} source={source} result={outcome}", flush=True)


def handle_job(client: Redis, message_id: str, fields: dict[str, str], source: str) -> None:
    try:
        process_job(client, message_id, fields, source)
    except (KeyError, ValueError, OSError, RuntimeError) as error:
        # Сообщение остаётся pending, а воркер может принять следующие задания.
        print(f"Задание из сообщения {message_id} осталось pending: {error}", flush=True)


def main() -> None:
    client = connect_redis()
    try:
        client.xgroup_create(STREAM, GROUP, id="0-0", mkstream=True)
    except ResponseError as error:
        if not str(error).startswith("BUSYGROUP"):
            raise

    consumer = socket.gethostname()
    claim_cursor = "0-0"
    while True:
        claim_cursor, claimed, _ = client.xautoclaim(
            STREAM, GROUP, consumer, CLAIM_IDLE_MS, start_id=claim_cursor, count=1
        )
        for message_id, fields in claimed:
            handle_job(client, message_id, fields, "claimed")

        streams = client.xreadgroup(GROUP, consumer, {STREAM: ">"}, count=1, block=1_000)
        for _, messages in streams:
            for message_id, fields in messages:
                handle_job(client, message_id, fields, "new")


if __name__ == "__main__":
    main()
