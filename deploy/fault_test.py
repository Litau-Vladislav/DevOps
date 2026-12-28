"""Проверяет восстановление одного воркера после двух контролируемых падений."""

import json
import subprocess
import time
import uuid
from pathlib import Path

FIXTURE = "file:///app/src/fixtures/quotes.html"
COMPOSE = ["docker", "compose", "--project-directory", str(Path(__file__).resolve().parent)]


def compose(*args: str, expected_code: int = 0, timeout: int = 40) -> str:
    result = subprocess.run(
        [*COMPOSE, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != expected_code:
        raise RuntimeError(
            f"{' '.join(args)} вернула {result.returncode}, ожидался код {expected_code}\n"
            f"{result.stdout}{result.stderr}"
        )
    return result.stdout.strip()


def jobs(*args: str) -> str:
    return compose(
        "run", "--rm", "--no-deps", "-T", "worker", "python", "src/jobs.py", *args
    )


def probe(job_id: str, message_id: str) -> dict:
    return json.loads(jobs("probe", job_id, message_id))


def wait_for_ack(job_id: str, message_id: str, source: str, outcome: str) -> None:
    expected = f"job_id={job_id} message_id={message_id} source={source} result={outcome}"
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if expected in compose("logs", "--no-color", "--tail", "100", "worker"):
            jobs("verify", job_id, "15")
            return
        time.sleep(1)
    raise RuntimeError(f"В журнале не найдено подтверждение {expected}")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def crash_and_recover(phase: str, outcome: str) -> None:
    job_id = f"fault-{uuid.uuid4().hex}"
    compose("stop", "worker")
    message_id = jobs("send", job_id, FIXTURE)
    compose(
        "run", "--rm", "--no-deps", "-T", "--name", "quotes-scraper-fault-worker",
        "-e", f"FAULT_JOB_ID={job_id}", "-e", f"FAULT_PHASE={phase}", "worker",
        expected_code=42,
    )

    crashed = probe(job_id, message_id)
    require(
        [entry["message_id"] for entry in crashed["pending"]] == [message_id],
        f"После сбоя сообщение {message_id} отсутствует в PEL",
    )
    require(not crashed["temporary_exists"], "Остался временный файл")
    require(crashed["exists"] == (phase == "after-write"), "Файл появился в неверной точке")
    print(f"{phase} — сообщение {message_id} осталось pending, файл {crashed['exists']}")

    compose("start", "worker")
    wait_for_ack(job_id, message_id, "claimed", outcome)
    recovered = probe(job_id, message_id)
    require(not recovered["pending"], f"Восстановленное сообщение {message_id} осталось pending")
    require(recovered["matching_files"] == [f"{job_id}.json"], "Ожидался единственный JSON")
    if crashed["result"] is not None:
        require(
            recovered["result"] == crashed["result"], "Готовый результат изменился при XAUTOCLAIM"
        )
    print(f"{message_id} — XAUTOCLAIM и XACK, результат {recovered['result']}")

    duplicate_id = jobs("send", job_id, FIXTURE)
    require(duplicate_id != message_id, "Не удалось отправить отдельное сообщение с тем же job_id")
    wait_for_ack(job_id, duplicate_id, "new", "reused")
    duplicate = probe(job_id, duplicate_id)
    require(
        duplicate["result"] == recovered["result"], "Дубликат изменил хеш или mtime результата"
    )
    require(duplicate["matching_files"] == recovered["matching_files"], "Дубликат создал другой файл")
    require(not duplicate["pending"], f"Дубликат {duplicate_id} остался pending")
    print(f"{duplicate_id} — дубликат подтверждён, хеш и mtime сохранены")


def main() -> None:
    active = set(compose("ps", "--status", "running", "--services").splitlines())
    require({"redis", "worker", "nginx"} <= active, "Сначала выполните make vm-deploy")
    crash_and_recover("before-write", "written")
    crash_and_recover("after-write", "reused")


if __name__ == "__main__":
    main()
