"""Хранит состояния заданий и очередь в Redis Hash и Streams."""

import json
from typing import TYPE_CHECKING

from storage import JOB_ID_PATTERN, validate_quotes

if TYPE_CHECKING:
    from redis import Redis

STREAM = "jobs"
GROUP = "scrapers"
FINAL_TTL_SECONDS = 86_400
MAX_RESULT_BYTES = 256 * 1024

# Redis TIME возвращает секунды и микросекунды Unix. Сохраняем секунды UTC.
_CREATE_JOB = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    return 0
end
local now = redis.call('TIME')[1]
redis.call('HSET', KEYS[1], 'status', 'queued', 'url', ARGV[2], 'attempts', '0', 'created_at', now)
local message = redis.pcall('XADD', KEYS[2], '*', 'job_id', ARGV[1])
if type(message) == 'table' and message.err then
    -- Lua не откатывает уже выполненные команды при ошибке XADD.
    redis.call('DEL', KEYS[1])
    return message
end
return 1
"""

_START_ATTEMPT = """
local key_type = redis.call('TYPE', KEYS[1]).ok
if key_type == 'none' then
    return false
end
if key_type ~= 'hash' then
    return -1
end

local job = redis.call('HMGET', KEYS[1], 'status', 'url', 'attempts', 'error',
                       'created_at', 'started_at', 'finished_at', 'token')
local status, url, attempts, reason, created_at, started_at, finished_at, token =
    job[1], job[2], tonumber(job[3]), job[4], job[5], job[6], job[7], job[8]
if not url or url == '' or not attempts or attempts < 0 or attempts ~= math.floor(attempts)
   or not tonumber(created_at) or (attempts > 0 and not tonumber(started_at)) then
    return -1
end
if status == 'done' or status == 'failed' then
    if attempts == 0 or not tonumber(finished_at)
       or (status == 'done' and redis.call('HSTRLEN', KEYS[1], 'result') == 0)
       or (status == 'failed' and (not reason or reason == '')) then
        return -1
    end
    return false
end
if status ~= 'queued' and (status ~= 'running' or not token or token == '' or attempts == 0) then
    return -1
end
-- Повтор запроса после потери ответа продолжает уже выданную попытку.
if status == 'running' and token == ARGV[1] then
    return url
end

if attempts >= tonumber(ARGV[2]) then
    if not reason or reason == '' then
        reason = ARGV[4]
    end
    local now = redis.call('TIME')[1]
    redis.call('HSET', KEYS[1], 'status', 'failed', 'error', reason, 'token', '', 'finished_at', now)
    redis.call('EXPIRE', KEYS[1], ARGV[3])
    return false
end

if attempts == 0 then
    started_at = redis.call('TIME')[1]
end
redis.call('HSET', KEYS[1], 'status', 'running', 'attempts', attempts + 1,
           'token', ARGV[1], 'started_at', started_at)
return url
"""

_FINISH_ATTEMPT = """
local job = redis.call('HMGET', KEYS[1], 'status', 'token')
if job[1] ~= 'running' or job[2] ~= ARGV[1] then
    return 0
end

if ARGV[2] == 'queued' then
    redis.call('HSET', KEYS[1], 'status', 'queued', 'error', ARGV[3], 'token', '')
elseif ARGV[2] == 'done' then
    local now = redis.call('TIME')[1]
    redis.call('HSET', KEYS[1], 'status', 'done', 'result', ARGV[3], 'token', '', 'error', '',
               'finished_at', now)
    redis.call('EXPIRE', KEYS[1], ARGV[4])
else
    local now = redis.call('TIME')[1]
    redis.call('HSET', KEYS[1], 'status', 'failed', 'error', ARGV[3], 'token', '', 'finished_at', now)
    redis.call('EXPIRE', KEYS[1], ARGV[4])
end
return 1
"""

_ACKNOWLEDGE = """
-- Запись принадлежит единственной группе. Удаляем её только после XACK.
if redis.call('XACK', KEYS[1], ARGV[1], ARGV[2]) == 1 then
    redis.call('XDEL', KEYS[1], ARGV[2])
end
"""


class JobStateError(RuntimeError):
    """Запись задания есть в Redis, но её состояние повреждено."""


def _job_key(job_id: str) -> str:
    if not JOB_ID_PATTERN.fullmatch(job_id):
        raise ValueError("Недопустимый идентификатор задания")
    return f"job:{job_id}"


def create_job(client: "Redis", job_id: str, url: str) -> None:
    """Создаёт состояние и публикует задание одной операцией."""
    if not url:
        raise ValueError("Укажите URL задания")
    if not client.eval(_CREATE_JOB, 2, _job_key(job_id), STREAM, job_id, url):
        raise ValueError("Задание с таким идентификатором уже существует")


def get_job_status(client: "Redis", job_id: str) -> dict[str, str] | None:
    """Возвращает только состояние и, при сбое, причину."""
    status, error = client.hmget(_job_key(job_id), ("status", "error"))
    if status is None:
        return None
    job = {"job_id": job_id, "status": status}
    if status == "failed":
        job["error"] = error
    return job


def get_job_result(client: "Redis", job_id: str) -> list[dict] | None:
    """Читает JSON, опубликованный вместе со статусом done."""
    result = client.hget(_job_key(job_id), "result")
    return None if result is None else json.loads(result)


def start_attempt(client: "Redis", job_id: str, token: str, max_attempts: int) -> str | None:
    """Выдаёт URL для попытки или None для окончательного или истёкшего задания.

    Отсутствующий Hash считается истёкшим. Повреждённая запись вызывает JobStateError.
    """
    if not token or max_attempts < 1:
        raise ValueError("Укажите токен и положительный лимит попыток")
    result = client.eval(
        _START_ATTEMPT, 1, _job_key(job_id), token, max_attempts, FINAL_TTL_SECONDS,
        "Исчерпан лимит попыток обработки задания",
    )
    if result == -1:
        raise JobStateError("Некорректное состояние задания в Redis")
    return result


def finish_attempt(
    client: "Redis",
    job_id: str,
    token: str,
    *,
    quotes: list[dict] | None = None,
    error: str | None = None,
    retry: bool = False,
) -> bool:
    """Сохраняет итог или возвращает задание в queued по активному токену."""
    if not token or (quotes is None) == (error is None) or (retry and quotes is not None):
        raise ValueError("Для завершения попытки укажите токен и результат или ошибку")
    if quotes is not None:
        validate_quotes(quotes)
        value = json.dumps(quotes, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(value.encode("utf-8")) > MAX_RESULT_BYTES:
            raise ValueError("Результат сбора превышает допустимый размер")
        status = "done"
    else:
        if not error or not error.strip():
            raise ValueError("Укажите причину ошибки")
        value = error
        status = "queued" if retry else "failed"
    return bool(client.eval(_FINISH_ATTEMPT, 1, _job_key(job_id), token, status, value, FINAL_TTL_SECONDS))


def acknowledge(client: "Redis", message_id: str) -> None:
    """Подтверждает сообщение о завершившемся задании и очищает Stream."""
    client.eval(_ACKNOWLEDGE, 1, STREAM, GROUP, message_id)
