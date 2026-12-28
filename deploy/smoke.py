"""Проверяет публичный сценарий API от создания задания до получения цитат."""

import http.client
import json
import math
import os
import signal
import socket
import ssl
import sys
import time
from urllib.parse import urlsplit

from src.storage import JOB_ID_PATTERN, validate_quotes

DEFAULT_API_URL = "https://quotes-scraper-web.onrender.com"
DEFAULT_TIMEOUT = "180"
QUOTES_URL = "https://quotes.toscrape.com/scroll"
MAX_RESPONSE_SIZE = 1024 * 1024


class SmokeError(Exception):
    """Проверка API завершилась ошибкой."""


class Progress:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.stage = "Проверка настроек"

    def elapsed(self) -> str:
        return f"{time.monotonic() - self.started:.1f} с"

    def report(self, message: str) -> None:
        print(f"[{self.elapsed()}] {message}", flush=True)


def deadline_expired(_signum: int | None = None, _frame: object = None) -> None:
    raise SmokeError("Истёк общий тайм-аут smoke-проверки")


def request_json(api_url: str, method: str, path: str, expected: int, deadline: float,
                 payload: dict[str, str] | None = None) -> object:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        deadline_expired()
    parts = urlsplit(api_url)
    if parts.scheme == "https":
        connection = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=remaining)
    else:
        connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=remaining)
    target = parts.path.rstrip("/") + path
    headers = {"Accept": "application/json"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    try:
        connection.request(method, target, body, headers)
        with connection.getresponse() as response:
            if response.status != expected:
                raise SmokeError(f"HTTP {response.status}, ожидался HTTP {expected}")
            data = response.read(MAX_RESPONSE_SIZE + 1)
        if len(data) > MAX_RESPONSE_SIZE:
            raise SmokeError("Слишком большой ответ API")
        return json.loads(data)
    except TimeoutError:
        if time.monotonic() >= deadline:
            deadline_expired()
        raise SmokeError("Тайм-аут сетевого соединения") from None
    except socket.gaierror:
        raise SmokeError("DNS не смог определить адрес API") from None
    except ssl.SSLError:
        raise SmokeError("Ошибка TLS при подключении к API") from None
    except (OSError, http.client.HTTPException):
        raise SmokeError("Не удалось получить HTTP-ответ") from None
    except (ValueError, RecursionError):
        raise SmokeError("Некорректный JSON или адрес API") from None
    finally:
        connection.close()


def check_api(api_url: str, deadline: float, progress: Progress) -> None:
    progress.stage = "Создание задания (POST /jobs)"
    progress.report(progress.stage)
    submission = request_json(api_url, "POST", "/jobs", 202, deadline, {"url": QUOTES_URL})
    job_id = submission.get("job_id") if isinstance(submission, dict) else None
    if not isinstance(job_id, str) or not JOB_ID_PATTERN.fullmatch(job_id):
        raise SmokeError("В ответе нет допустимого job_id")
    progress.report(f"API принял задание. job_id={job_id}")

    job_path = f"/jobs/{job_id}"
    poll_stage = f"Запрос статуса (GET {job_path})"
    progress.stage = poll_stage
    progress.report(progress.stage)
    last_status = None
    while True:
        progress.stage = poll_stage
        job = request_json(api_url, "GET", job_path, 200, deadline)
        if not isinstance(job, dict) or job.get("job_id") != job_id:
            raise SmokeError("Идентификатор задания не совпадает с запросом")
        status = job.get("status")
        if status not in ("queued", "running", "done", "failed"):
            raise SmokeError("В ответе неизвестный статус задания")
        if status != last_status:
            progress.report(f"Статус задания: {status}")
            last_status = status
        if status == "failed":
            raise SmokeError("Задание завершилось со статусом failed")
        if status == "done":
            progress.stage = f"Получение результата (GET {job_path}/result)"
            progress.report(progress.stage)
            result = request_json(api_url, "GET", f"{job_path}/result", 200, deadline)
            validate_quotes(result)
            if time.monotonic() >= deadline:
                deadline_expired()
            progress.report(f"Задание {job_id} завершено. Получено цитат: {len(result)}")
            return
        progress.stage = f"Ожидание задания {job_id}, последний статус: {status}"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            deadline_expired()
        time.sleep(min(2, remaining))


def main() -> int:
    progress = Progress()
    try:
        try:
            timeout = float(os.environ.get("SMOKE_TIMEOUT", DEFAULT_TIMEOUT))
        except ValueError:
            timeout = 0
        if not math.isfinite(timeout) or timeout <= 0:
            raise SmokeError("SMOKE_TIMEOUT должен быть конечным положительным числом секунд")

        api_url = os.environ.get("API_URL", DEFAULT_API_URL)
        try:
            parts = urlsplit(api_url)
            port = parts.port
        except ValueError:
            raise SmokeError("API_URL должен быть корректным HTTP(S)-адресом") from None
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
            or port == 0
            or "?" in api_url
            or "#" in api_url
            or any(char.isspace() for char in api_url)
        ):
            raise SmokeError("API_URL должен быть корректным HTTP(S)-адресом")

        deadline = progress.started + timeout
        previous_handler = signal.signal(signal.SIGALRM, deadline_expired)
        try:
            # Таймер ограничивает всю проверку, поскольку тайм-аут сокета действует на одну операцию.
            signal.setitimer(signal.ITIMER_REAL, max(0, deadline - time.monotonic()))
            check_api(api_url, deadline, progress)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)
    except OverflowError:
        print(f"[{progress.elapsed()}] SMOKE_TIMEOUT слишком велик", file=sys.stderr, flush=True)
        return 1
    except (SmokeError, ValueError) as error:
        print(
            f"[{progress.elapsed()}] Smoke-проверка не прошла. {progress.stage}. {error}",
            file=sys.stderr,
            flush=True,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
