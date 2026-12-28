"""Проверяет запуск API, воркера и доступ Web к Valkey."""

import signal
import subprocess
import time

from redis.exceptions import RedisError

from jobs import connect_redis

EXPECTED_PROCESSES = {"api", "worker"}
STATUS_COMMAND = [
    "supervisorctl", "-c", "/etc/supervisor/supervisord.conf", "status", "api", "worker"
]
PING_ERROR = "Web не получил PONG от Valkey. Проверьте конфигурацию подключения."


def check_processes() -> None:
    deadline = time.monotonic() + 15
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            status = subprocess.run(
                STATUS_COMMAND, capture_output=True, text=True, timeout=min(remaining, 3)
            )
        except (OSError, subprocess.TimeoutExpired):
            time.sleep(1)
            continue
        running = {
            fields[0]
            for line in status.stdout.splitlines()
            if len(fields := line.split()) >= 2 and fields[1] == "RUNNING"
        }
        if status.returncode == 0 and running == EXPECTED_PROCESSES:
            return
        time.sleep(1)
    raise SystemExit("Supervisor не подтвердил запуск API и воркера. Выполните make dev-status.")


def ping_timeout(_signum: int, _frame: object) -> None:
    raise SystemExit(PING_ERROR)


def check_valkey() -> None:
    # Общий тайм-аут включает DNS и повторные попытки клиента Redis.
    signal.signal(signal.SIGALRM, ping_timeout)
    signal.alarm(12)
    try:
        with connect_redis() as client:
            if client.ping() is not True:
                raise SystemExit(PING_ERROR)
    except (OSError, RedisError, ValueError):
        raise SystemExit(PING_ERROR) from None
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    check_processes()
    check_valkey()
    print("API и воркер в RUNNING. Web получил PONG от Valkey.")
