"""При необходимости обновляет индексы APT и проверяет кандидатов Docker."""

import argparse
import os
import subprocess
import sys
from urllib.parse import urlsplit


def missing_candidates(cache, packages: list[str], repository: str, release: str) -> list[str]:
    site = urlsplit(repository).hostname
    missing = []
    for package in packages:
        candidate = cache[package].candidate if package in cache else None
        if candidate is None or not any(
            origin.site == site
            and origin.archive == release
            and origin.component == "stable"
            and origin.trusted
            for origin in candidate.origins
        ):
            missing.append(package)
    return missing


def refresh_indexes() -> bool:
    try:
        update = subprocess.run(
            ["apt-get", "update", "--error-on=any"],
            env=os.environ | {"LC_ALL": "C"},
            check=False,
        )
    except OSError as error:
        print(f"Не удалось запустить обновление индексов APT. {error}", file=sys.stderr)
        return False
    if update.returncode != 0:
        print(f"Обновление индексов APT завершилось с кодом {update.returncode}.", file=sys.stderr)
    return update.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository")
    parser.add_argument("release")
    parser.add_argument("packages", nargs="+")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    update_ok = not args.refresh or refresh_indexes()

    try:
        # Этот же модуль использует предшествующая задача ansible.builtin.apt.
        import apt

        missing = missing_candidates(apt.Cache(), args.packages, args.repository, args.release)
    except (ImportError, OSError, SystemError) as error:
        print(f"Не удалось проверить кандидатов пакетов Docker. {error}", file=sys.stderr)
        return 1

    if missing:
        print(
            f"Нет кандидатов из официального репозитория Docker для пакетов {', '.join(missing)}.",
            file=sys.stderr,
        )
    return int(not update_ok or bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
