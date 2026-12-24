"""Валидация и атомарная запись результатов скрапера."""

import json
import os
import re
from pathlib import Path

JOB_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def result_paths(directory: Path, job_id: str) -> tuple[Path, Path]:
    if not JOB_ID_PATTERN.fullmatch(job_id):
        raise ValueError("Недопустимый идентификатор задания")
    return directory / f"{job_id}.json", directory / f".{job_id}.json.tmp"


def validate_quotes(quotes: object) -> None:
    if not isinstance(quotes, list) or not quotes:
        raise ValueError("Ожидается непустой JSON-массив цитат")
    for quote in quotes:
        if (
            not isinstance(quote, dict)
            or not isinstance(quote.get("text"), str)
            or not quote["text"].strip()
            or not isinstance(quote.get("author"), str)
            or not quote["author"].strip()
            or not isinstance(quote.get("tags"), list)
            or not all(isinstance(tag, str) for tag in quote["tags"])
        ):
            raise ValueError("Некорректная структура цитаты")


def read_result(path: Path) -> bytes:
    content = path.read_bytes()
    validate_quotes(json.loads(content))
    return content


def sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_result(path: Path, temporary_path: Path, quotes: list[dict]) -> None:
    validate_quotes(quotes)
    with temporary_path.open("w", encoding="utf-8") as result:
        json.dump(quotes, result, ensure_ascii=False, indent=2)
        result.write("\n")
        result.flush()
        os.fsync(result.fileno())
    # Оба имени находятся в одном каталоге, поэтому читатели видят только целый JSON.
    temporary_path.replace(path)
    sync_directory(path.parent)
