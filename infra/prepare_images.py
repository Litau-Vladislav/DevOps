"""Подготовка Linux-образов на управляющем узле для доставки через Ansible."""

import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVISION_LABEL = "lab.quotes.build-revision"
NETWORK_ERROR = re.compile(
    r"timed out|i/o timeout|connection timeout|handshake timeout|readtimeout|"
    r"deadline exceeded|DeadlineExceeded|network is unreachable|"
    r"no route to host|connection (reset|aborted|refused)|temporary failure in name resolution|"
    r"unexpected EOF|failed to establish a new connection|could not resolve|"
    r"502 Bad Gateway|503 Service Unavailable|504 Gateway Timeout",
    re.IGNORECASE,
)


def build_revision(root: Path) -> str:
    """Учитываем только разрешённые файлы контекста и инструкции сборки."""
    digest = hashlib.sha256()
    inputs = [
        ".dockerignore", "Dockerfile", "deploy/supervisord.conf", "pyproject.toml", "uv.lock",
        "src/api.py", "src/fixtures/quotes.html", "src/jobs.py", "src/redis_storage.py",
        "src/scraper.py", "src/storage.py", "src/worker.py",
    ]
    for name in inputs:
        digest.update(name.encode() + b"\0")
        digest.update(hashlib.sha256((root / name).read_bytes()).digest())
    return digest.hexdigest()


def fingerprint(image: dict) -> str:
    """Сравниваем содержимое одной платформы независимо от индекса других платформ."""
    # Версии Engine могут опускать пустые поля конфигурации.
    config = {key: value for key, value in image["Config"].items() if value}
    data = [image["Os"], image["Architecture"], image["RootFS"]["Layers"], config]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def inspect_image(name: str, platform: str) -> dict | None:
    result = subprocess.run(
        ["docker", "image", "inspect", name], capture_output=True, text=True
    )
    if result.returncode:
        if "no such image" in result.stderr.lower() or "no such object" in result.stderr.lower():
            return None
        raise RuntimeError(result.stderr.strip())
    image = json.loads(result.stdout)[0]
    if f"{image['Os']}/{image['Architecture']}" != platform:
        # На управляющем узле могут одновременно храниться варианты для разных CPU.
        selected = subprocess.run(
            ["docker", "image", "inspect", "--platform", platform, name],
            capture_output=True, text=True,
        )
        if selected.returncode:
            if re.search("platform|no such image|not found", selected.stderr, re.IGNORECASE):
                return None
            raise RuntimeError(selected.stderr.strip())
        image = json.loads(selected.stdout)[0]
        if f"{image['Os']}/{image['Architecture']}" != platform:
            raise RuntimeError(f"Для {name} ожидалась платформа {platform}")
    return image


def acquire_image(args: list[str]) -> None:
    """Повторяем только операции с признаками временной ошибки сети."""
    for attempt in range(1, 6):
        result = subprocess.run(
            ["docker", *args], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        if result.returncode == 0:
            return
        if attempt == 5 or not NETWORK_ERROR.search(result.stdout):
            raise RuntimeError(result.stdout.strip())
        print(f"Сетевой сбой при выполнении docker {args[0]}, попытка {attempt}/5", file=sys.stderr)
        time.sleep(10)


def prepare_images(platform: str, services: dict, revision: str) -> dict:
    images = []
    changed = False
    for service, config in services.items():
        name = config["image"]
        image = inspect_image(name, platform)
        if service == "worker":
            labels = (image["Config"].get("Labels") or {}) if image else {}
            if labels.get(REVISION_LABEL) != revision:
                acquire_image([
                    "buildx", "build", "--load", "--progress=plain", "--platform", platform,
                    "--label", f"{REVISION_LABEL}={revision}", "--tag", name, ".",
                ])
                image = None
        elif not image:
            acquire_image(["pull", "--platform", platform, name])
        if not image:
            changed = True
            image = inspect_image(name, platform)
            if not image:
                raise RuntimeError(f"После подготовки отсутствует {name} для {platform}")
        if service == "worker" and (image["Config"].get("Labels") or {}).get(REVISION_LABEL) != revision:
            raise RuntimeError("Ревизия собранного воркера не совпала с исходниками")
        images.append({"name": name, "fingerprint": fingerprint(image)})
    return {"changed": changed, "images": images}


if __name__ == "__main__":
    try:
        if sys.argv[1] == "inspect":
            current = inspect_image(sys.argv[2], sys.argv[3])
            print(fingerprint(current) if current else "missing")
        else:
            print(json.dumps(prepare_images(sys.argv[1], json.loads(sys.argv[2]), build_revision(ROOT))))
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
