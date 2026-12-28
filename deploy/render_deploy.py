"""Инициирует развёртывание сервиса через секретный Render Deploy Hook."""

import http.client
import os
import re
import sys
from urllib.parse import parse_qs, urlsplit

RENDER_HOST = "api.render.com"
HTTP_TIMEOUT = 30


def main() -> int:
    hook_url = os.environ.get("RENDER_DEPLOY_HOOK_URL")
    if not hook_url:
        print("Задайте RENDER_DEPLOY_HOOK_URL в окружении", file=sys.stderr)
        return 1

    try:
        parts = urlsplit(hook_url)
        keys = parse_qs(parts.query, keep_blank_values=True).get("key", [])
        if (
            parts.scheme != "https"
            or parts.netloc != RENDER_HOST
            or not re.fullmatch(r"/deploy/srv-[A-Za-z0-9-]+", parts.path)
            or "#" in hook_url
            or any(not 33 <= ord(char) <= 126 for char in hook_url)
            or len(keys) != 1
            or not keys[0].strip()
        ):
            raise ValueError
    except ValueError:
        print("В RENDER_DEPLOY_HOOK_URL ожидается HTTPS-адрес Render Deploy Hook", file=sys.stderr)
        return 1

    try:
        # HTTPSConnection не следует перенаправлениям и не читает настройки прокси.
        connection = http.client.HTTPSConnection(RENDER_HOST, timeout=HTTP_TIMEOUT)
        try:
            connection.request("POST", f"{parts.path}?{parts.query}", body=b"")
            with connection.getresponse() as response:
                status = response.status
        finally:
            connection.close()
    except (OSError, http.client.HTTPException, ValueError):
        print("Не удалось получить ответ от Render Deploy Hook", file=sys.stderr)
        return 1

    if status == 200:
        print("Render запустил развёртывание. Проверьте его статус в Render Dashboard.")
        return 0
    if status == 202:
        print("Render поставил развёртывание в очередь. Проверьте его статус в Render Dashboard.")
        return 0
    print(f"Render Deploy Hook вернул HTTP {status}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
