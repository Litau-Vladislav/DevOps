"""HTTP-интерфейс очереди заданий и результатов скрапера."""

import os
from collections.abc import Iterator
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Path, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from redis import Redis
from redis.exceptions import RedisError

from jobs import PUBLIC_URL, connect_redis, submit_job, validate_url
from redis_storage import get_job_result, get_job_status
from storage import JOB_ID_PATTERN, validate_quotes

DEFAULT_FRONTEND_ORIGIN = "https://litau-vladislav.github.io"
STORAGE_UNAVAILABLE = "Хранилище заданий временно недоступно"
PUBLIC_JOB_ERRORS = (
    "Превышено время сбора цитат",
    "Исчерпан лимит попыток обработки задания",
)


class JobRequest(BaseModel):
    url: str

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        return validate_url(value)


class ErrorResponse(BaseModel):
    detail: str


VALIDATION_RESPONSE = {422: {"model": ErrorResponse, "description": "Ошибка валидации запроса"}}


def get_redis() -> Iterator[Redis]:
    try:
        client = connect_redis()
    except ValueError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORAGE_UNAVAILABLE) from error
    try:
        yield client
    finally:
        client.close()


RedisClient = Annotated[Redis, Depends(get_redis)]
JobId = Annotated[str, Path(pattern=f"^{JOB_ID_PATTERN.pattern}$")]


def read_job_status(client: Redis, job_id: str) -> dict[str, str]:
    job = get_job_status(client, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Задание не найдено")
    if job["status"] not in ("queued", "running", "done", "failed"):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORAGE_UNAVAILABLE)
    if job["status"] == "failed" and job.get("error") not in PUBLIC_JOB_ERRORS:
        job["error"] = "Не удалось собрать цитаты"
    return job


def create_app() -> FastAPI:
    app = FastAPI(title="Скрапер цитат")
    origin = os.environ.get("FRONTEND_ORIGIN", DEFAULT_FRONTEND_ORIGIN)
    parts = urlsplit(origin)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or "*" in origin
        or origin != f"{parts.scheme}://{parts.netloc}"
        or any(char.isspace() for char in origin)
    ):
        raise ValueError("FRONTEND_ORIGIN должен содержать один HTTP(S) origin без пути")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, _error: RequestValidationError) -> JSONResponse:
        detail = "Недопустимый идентификатор задания"
        if request.method == "POST":
            detail = f"Укажите URL {PUBLIC_URL} в поле url"
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": detail},
        )

    @app.exception_handler(RedisError)
    @app.exception_handler(UnicodeError)
    async def storage_error(_request: Request, _error: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": STORAGE_UNAVAILABLE},
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/jobs",
        status_code=status.HTTP_202_ACCEPTED,
        responses={
            400: {"model": ErrorResponse, "description": "Не удалось прочитать тело запроса"},
            **VALIDATION_RESPONSE,
        },
    )
    def post_job(request: JobRequest, client: RedisClient) -> dict[str, str]:
        try:
            job_id = submit_job(client, request.url)
        except ValueError as error:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORAGE_UNAVAILABLE) from error
        return {"job_id": job_id}

    @app.get("/jobs/{job_id}", responses=VALIDATION_RESPONSE)
    def job_status(job_id: JobId, client: RedisClient) -> dict[str, str]:
        return read_job_status(client, job_id)

    @app.get("/jobs/{job_id}/result", responses=VALIDATION_RESPONSE)
    def job_result(job_id: JobId, client: RedisClient) -> list[dict]:
        job = read_job_status(client, job_id)
        if job["status"] != "done":
            raise HTTPException(status.HTTP_409_CONFLICT, "Результат задания недоступен")
        try:
            result = get_job_result(client, job_id)
            if result is None:
                # TTL мог истечь между чтением статуса и получением результата.
                read_job_status(client, job_id)
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORAGE_UNAVAILABLE)
            validate_quotes(result)
        except ValueError as error:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORAGE_UNAVAILABLE) from error
        return result

    return app


app = create_app()
