# Проверка восстановления асинхронного скрапера

[Облачный сценарий](../README.md) · [ADR](adr/0001-cloud-platform.md)

Опыты 1–5 выполняются из корня проекта в Bash на выделенном локальном стенде `quotes-cloud-dev`. Используйте локальный Docker-контекст и проводите по одному опыту. До старта каждого опыта дождитесь завершения предыдущих заданий. Шестой опыт использует учебный Web Service на Render.

Запустите `make dev` в отдельном терминале и откройте `http://localhost:5173`. В терминале для опытов задайте вспомогательные команды. `lag` в `XINFO GROUPS` показывает сообщения, которые группа ещё не получила, а `XPENDING` показывает уже выданные, но неподтверждённые сообщения. При сравнении результатов `pipefail` не позволит принять хеш пустого вывода за результат неудачного HTTP-запроса.

```bash
API_URL=http://127.0.0.1:8000
QUOTES_URL=https://quotes.toscrape.com/scroll

quotes_compose() {
  docker compose --env-file /dev/null --project-name quotes-cloud-dev -f deploy/compose.dev.yaml "$@"
}

supervisor() {
  quotes_compose exec -T web supervisorctl -c /etc/supervisor/supervisord.conf "$@"
}

valkey() {
  quotes_compose exec -T valkey valkey-cli "$@"
}

submit_job() (
  set -o pipefail
  curl -fsS --max-time 10 "$API_URL/jobs" \
    -H 'Content-Type: application/json' \
    -d "{\"url\":\"$QUOTES_URL\"}" |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["job_id"])'
)

job_status() (
  set -o pipefail
  curl -fsS --max-time 10 "$API_URL/jobs/${1:?укажите job_id}" |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["status"])'
)

wait_done() {
  local job_id="$1" deadline=$((SECONDS + ${2:-240})) status
  while (( SECONDS < deadline )); do
    status=$(job_status "$job_id") || return 1
    case "$status" in
      done) return 0 ;;
      failed) printf 'Задание %s завершилось с ошибкой.\n' "$job_id" >&2; return 1 ;;
    esac
    sleep 2
  done
  printf 'Истёк тайм-аут ожидания задания %s.\n' "$job_id" >&2
  return 1
}

result_hash() (
  set -o pipefail
  curl -fsS --max-time 90 "$API_URL/jobs/${1:?укажите job_id}/result" | sha256sum
)
```

## 1. Перезапуск API после завершения задания

Отправьте задание, дождитесь `done` и вычислите SHA-256 исходного ответа. Перезапустите только процесс API и сравните ответ для того же `job_id`.

```bash
(
  set -e
  JOB_ID=$(submit_job)
  wait_done "$JOB_ID"
  BEFORE=$(result_hash "$JOB_ID")
  supervisor restart api
  make dev-ready
  test "$(job_status "$JOB_ID")" = done
  AFTER=$(result_hash "$JOB_ID")
  test "$BEFORE" = "$AFTER"
  printf '%s %s\n' "$JOB_ID" "$AFTER"
)
```

**Ожидается.** API после запуска снова читает сохранённый результат из Valkey, контрольная сумма совпадает.

**Наблюдалось.** Пользователь получил прежний JSON для того же `job_id`. SHA-256 совпал.

## 2. Задание при остановленном воркере

```bash
supervisor stop worker
```

Отправьте `https://quotes.toscrape.com/scroll` через форму Vite. В браузере отображается `queued`. Пока воркер остановлен, проверьте очередь, затем запустите воркер. Если прервали опыт после остановки, верните воркер командой `supervisor start worker`.

```bash
valkey XINFO GROUPS jobs
valkey XPENDING jobs scrapers
supervisor start worker
```

Дождитесь результата в браузере и снова проверьте `valkey XINFO GROUPS jobs` и `valkey XPENDING jobs scrapers`.

**Ожидается.** API ставит задачу в очередь, при остановленном воркере `lag=1` и `pending=0`. После старта воркер обрабатывает задание, интерфейс показывает цитаты, очередь пуста.

**Наблюдалось.** Пользователь зафиксировал `queued`, `lag=1` и `pending=0`. После запуска воркера то же задание перешло в `done`, браузер показал 100 цитат, `lag` вернулся к нулю.

## 3. Перезапуск воркера при `running`

Отправьте задание и перезапустите воркер сразу после наблюдения статуса `running`.

```bash
(
  set -eo pipefail
  JOB_ID=$(submit_job)
  DEADLINE=$((SECONDS + 30))
  while :; do
    STATUS=$(job_status "$JOB_ID")
    if [[ "$STATUS" == running ]]; then
      break
    fi
    if [[ "$STATUS" != queued ]] || (( SECONDS >= DEADLINE )); then
      printf 'Не удалось наблюдать running для %s. Статус %s.\n' "$JOB_ID" "$STATUS" >&2
      exit 1
    fi
    sleep 1
  done
  supervisor restart worker
  PENDING=$(valkey --raw XPENDING jobs scrapers - + 1)
  MESSAGE_ID=${PENDING%%$'\n'*}
  [[ "$MESSAGE_ID" =~ ^[0-9]+-[0-9]+$ ]]
  ENTRY=$(valkey --raw XRANGE jobs "$MESSAGE_ID" "$MESSAGE_ID")
  [[ "$ENTRY" == "$(printf '%s\n' "$MESSAGE_ID" job_id "$JOB_ID")" ]]
  printf 'Задание %s ожидает подтверждения сообщения %s.\n' "$JOB_ID" "$MESSAGE_ID"

  wait_done "$JOB_ID" 360
  DEADLINE=$((SECONDS + 10))
  while :; do
    PENDING=$(valkey --raw XPENDING jobs scrapers "$MESSAGE_ID" "$MESSAGE_ID" 1)
    if [[ -z "$PENDING" ]] &&
      quotes_compose logs --no-color web |
        grep -F "job_id=$JOB_ID message_id=$MESSAGE_ID source=claimed"; then
      break
    fi
    if (( SECONDS >= DEADLINE )); then
      printf 'Для сообщения %s не получены подтверждение и запись в журнале.\n' "$MESSAGE_ID" >&2
      exit 1
    fi
    sleep 1
  done
)
```

**Ожидается.** Прерванное задание остаётся в списке неподтверждённых сообщений. Примерно через 180 секунд с последней доставки воркер забирает то же сообщение через `XAUTOCLAIM`. Воркер записывает `done` в Hash, выполняет `XACK`, затем пишет `source=claimed` в журнал. После первого ответа API со статусом `done` проверка даёт до 10 секунд на исчезновение сообщения из PEL и появление строки журнала.

**Наблюдалось.** Пользователь зафиксировал запись в `XPENDING` после перезапуска, повторный захват примерно через 180 секунд с доставки и завершение по исходному идентификатору.

## 4. Аварийное завершение скрапера

В локальном Web-контейнере запустите скрипт ниже. В течение 60 секунд отправьте через форму Vite одно обычное задание. Скрипт ищет дочерний Python-процесс сбора по двум точным аргументам команды и отправляет `SIGKILL` через дескриптор процесса. Для этого варианта нужны Python 3.11 или новее в контейнере, ядро Linux с поддержкой pidfd и разрешённые вызовы `pidfd_open` и `pidfd_send_signal` в профиле контейнера. Если скрипт не успел найти процесс, он завершится с ошибкой по тайм-ауту.

```bash
quotes_compose exec -T web python - <<'PY'
import os
import signal
import time
from pathlib import Path

deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            pid = int(cmdline.parent.name)
            process = os.pidfd_open(pid)
            try:
                args = cmdline.read_bytes().split(b"\0")
                if args[2:4] != [b"/app/src/worker.py", b"--scrape"]:
                    continue
                signal.pidfd_send_signal(process, signal.SIGKILL)
            finally:
                os.close(process)
            print(f"Остановлен процесс скрапера PID={pid}")
            raise SystemExit(0)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    time.sleep(0.1)
raise SystemExit("За 60 секунд не найден дочерний процесс скрапера")
PY

make dev-status
valkey XPENDING jobs scrapers
```

Проверьте состояние `failed` и ошибку в интерфейсе. Если проверили `XPENDING` до завершения обработки, повторите её после появления ошибки. Затем повторно отправьте тот же URL через форму после завершения скрипта.

**Ожидается.** Воркер записывает ошибку и подтверждает сообщение. API и воркер остаются в `RUNNING`. Новый запуск может завершиться успешно.

**Наблюдалось.** Пользователь увидел `failed`, оба процесса в `RUNNING` и `pending=0`. Повторная отправка через форму прошла успешно. Приведённый вариант скрипта с pidfd проверен синтаксически.

## 5. Повторная доставка для готового задания

Возьмите `job_id` завершённого локального задания, например из ответа `POST /jobs` во вкладке Network браузера. Сохраните поля Hash и SHA-256 ответа. Добавьте в Stream дубликат для того же `job_id` при остановленном воркере.

```bash
HASH_BEFORE=
RESULT_BEFORE=
MESSAGE_ID=
read -r -p 'Локальный job_id готового задания: ' JOB_ID
test -n "$JOB_ID" && test "$(job_status "$JOB_ID")" = done &&
  HASH_BEFORE=$(valkey --raw HMGET "job:$JOB_ID" status attempts started_at finished_at) &&
  RESULT_BEFORE=$(result_hash "$JOB_ID") &&
  MESSAGE_ID=$(
    trap 'status=$?; supervisor start worker >&2 || exit 1; exit "$status"' EXIT
    supervisor stop worker >&2 || exit 1
    ID=$(valkey --raw XADD jobs '*' job_id "$JOB_ID") || exit 1
    if ! [[ "$ID" =~ ^[0-9]+-[0-9]+$ ]]; then
      printf 'XADD не вернул идентификатор сообщения.\n' >&2
      exit 1
    fi
    ENTRY=$(valkey --raw XRANGE jobs "$ID" "$ID") || exit 1
    if [[ "$ENTRY" != "$(printf '%s\n' "$ID" job_id "$JOB_ID")" ]]; then
      printf 'В Stream нет ожидаемого дубликата %s.\n' "$ID" >&2
      exit 1
    fi
    printf '%s\n' "$ID"
  ) || { MESSAGE_ID=; printf 'Не удалось подготовить повторную доставку.\n' >&2; }
```

Дождитесь одновременно нулевых `lag` и `pending`. Убедитесь, что конкретная запись исчезла и из Stream, и из списка неподтверждённых сообщений. Воркер удаляет запись из Stream после подтверждения.

```bash
valkey XINFO GROUPS jobs
valkey XPENDING jobs scrapers

[[ "$MESSAGE_ID" =~ ^[0-9]+-[0-9]+$ ]] &&
  ENTRY=$(valkey --raw XRANGE jobs "$MESSAGE_ID" "$MESSAGE_ID") &&
  PENDING=$(valkey --raw XPENDING jobs scrapers "$MESSAGE_ID" "$MESSAGE_ID" 1) &&
  test -z "$ENTRY" && test -z "$PENDING" &&
  HASH_AFTER=$(valkey --raw HMGET "job:$JOB_ID" status attempts started_at finished_at) &&
  RESULT_AFTER=$(result_hash "$JOB_ID") &&
  test -n "$RESULT_BEFORE" &&
  test "$HASH_BEFORE" = "$HASH_AFTER" &&
  test "$RESULT_BEFORE" = "$RESULT_AFTER" &&
  printf 'Поля задания и SHA-256 результата совпали.\n'
```

**Ожидается.** Воркер видит готовый статус и подтверждает дубликат. Поля `status`, `attempts`, `started_at`, `finished_at` и контрольная сумма результата совпадают.

**Наблюдалось.** Пользователь подтвердил `lag=0`, `pending=0` и прежние значения Hash и SHA-256.

## 6. Новый деплой Render Web с сохранением результата

Выполните проверку учебного API. Возьмите `job_id` из строки `API принял задание` в выводе успешного `make smoke`. Введите его в том же терминале и сохраните SHA-256 результата.

```bash
API_URL=https://quotes-scraper-web.onrender.com
make smoke API_URL="$API_URL"

BEFORE=
read -r -p 'Облачный job_id из make smoke: ' JOB_ID
test -n "$JOB_ID" && test "$(job_status "$JOB_ID")" = done &&
  BEFORE=$(result_hash "$JOB_ID") && printf '%s\n' "$BEFORE"
```

[Вызовите Deploy Hook](../README.md#обновление-api-и-сквозная-проверка) для Web Service. Введите URL скрытым вводом в Bash. После запуска дождитесь статуса `Live` у нового деплоя в Render Dashboard.

```bash
(
  read -r -s -p 'Render Deploy Hook URL: ' RENDER_DEPLOY_HOOK_URL || exit 1
  printf '\n'
  export RENDER_DEPLOY_HOOK_URL
  make deploy
)
```

```bash
test -n "$BEFORE" && test "$(job_status "$JOB_ID")" = done &&
  AFTER=$(result_hash "$JOB_ID") &&
  test "$BEFORE" = "$AFTER" &&
  printf '%s %s\n' "$JOB_ID" "$AFTER"
```

**Ожидается.** После нового развёртывания Web Service возвращаются статус `done` и исходный результат. Оба хранятся во внешнем Key Value с TTL 24 часа.

**Наблюдалось.** У пользователя `make smoke` получил 100 цитат. После статуса `Live` исходный `job_id` возвращал результат с той же SHA-256.
