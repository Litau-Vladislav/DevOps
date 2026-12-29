# Асинхронный скрапер цитат

Frontend опубликован на GitHub Pages. При проверке задания через Swagger API на Render вернул 100 цитат для `https://quotes.toscrape.com/scroll`. [Сайт проекта](https://litau-vladislav.github.io/DevOps/), [публичный API](https://quotes-scraper-web.onrender.com).

[Локальный запуск](#локальный-запуск) · [Опыты с отказами](docs/fault-tolerance.md) · [ADR](docs/adr/0001-cloud-platform.md) · [Предыдущий сценарий Ubuntu VM](docs/ubuntu-vm.md)

## Команды облачного сценария

Выполняйте команды из корня проекта. Для локальной разработки нужны Python 3.11 или новее, uv, Node.js 22.18 или новее, npm и Docker Compose v2. `make install` устанавливает `yamllint` из группы `dev`. Цель `make lint` ищет его в `.venv/bin/`, `.venv-devops/bin/` и затем в `PATH`. Путь можно задать через `YAMLLINT`.

| Команда | Действие |
| --- | --- |
| `make install` | Синхронизирует Python-зависимости из `uv.lock`, включая группу `dev`, и устанавливает frontend-зависимости через `npm ci`. |
| `make dev` | Запускает локальные API, воркер и Valkey, проверяет их готовность и запускает Vite в текущем терминале. |
| `make lint` | Проверяет YAML, синтаксис Python и типы TypeScript. |
| `make test` | Запускает unit-тесты Python и frontend. |
| `make deploy` | Запрашивает новый деплой API на Render через Deploy Hook. |
| `make smoke` | Проверяет путь от отправки задания до получения цитат через HTTP. |
| `make logs` | Следит за журналами локального Compose. Эквивалент `make dev-logs`. |
| `make clean` | Удаляет `frontend/dist/` и каталоги байткода `__pycache__/` внутри `src/`, `tests/`, `deploy/` и `infra/`. |

## Очередь и хранилище для облачного сценария

Текущий Worker читает идентификатор из Redis Stream `jobs`, забирает URL из Hash задания и сохраняет в том же Hash статус и JSON либо ошибку. Порядок записи и восстановления описан в [ADR](docs/adr/0001-cloud-platform.md).

```text
POST URL → FastAPI → Redis Hash (queued) + Stream (job_id)
             → Worker (running) → Chromium
             → Redis Hash (done + JSON / failed + ошибка) → XACK
GET статус или результат ← FastAPI ← Redis Hash
```

## Первый деплой API на Render

Текущая конфигурация рассчитана на `Dockerfile` и `render.yaml` в корне репозитория.

1. После публикации изменений в ветке `feat/cloud-async-service` откройте Render Dashboard и выберите **New → Blueprint → Connect** у репозитория проекта. Укажите имя Blueprint и эту ветку. Оставьте **Blueprint Path** равным `render.yaml`, если файлы лабораторной находятся в корне репозитория. Если они размещены в подкаталоге `Lab1/`, перед публикацией задайте `rootDir: Lab1` в описании Web Service и выберите `Lab1/render.yaml` в Dashboard. [Настройка корневого каталога](https://render.com/docs/monorepo-support).
2. Перед **Deploy Blueprint** проверьте план. Web Service `quotes-scraper-web` и Key Value `quotes-scraper-kv` должны быть на тарифе **Free** в одном регионе **Frankfurt**. Оба ресурса были созданы и проверены без добавления банковской карты. Render передаёт внутренний адрес Key Value в `REDIS_URL` через ссылку между ресурсами в [render.yaml](render.yaml). Для первого деплоя вводить секреты или добавлять их в репозиторий не требуется. [Инструкция Render для Blueprint](https://render.com/docs/infrastructure-as-code).
3. Нажмите **Deploy Blueprint** и дождитесь завершения сборки и запуска Web Service. Скопируйте его фактический публичный HTTPS-адрес из Dashboard. Автодеплой приложения при push отключён через `autoDeployTrigger: "off"`. Для выкладки нового коммита используйте `make deploy` или **Manual Deploy** у Web Service. У Blueprint отдельный **Auto Sync**, который по умолчанию применяет изменения YAML. Для ручного управления после создания выберите в настройках Blueprint **Auto Sync → No**, затем используйте **Manual sync** для применения новых конфигураций. [Выкладка приложения](https://render.com/docs/deploys), [синхронизация Blueprint](https://render.com/docs/infrastructure-as-code#disabling-automatic-sync).

### Обновление API и сквозная проверка

Возьмите URL в **Settings → Deploy Hook** сервиса `quotes-scraper-web` в Render Dashboard. URL содержит секрет. Вставьте его при скрытом вводе в Bash из корня проекта. Переменная доступна только внутри этой группы команд. [Deploy Hooks в Render](https://render.com/docs/deploy-hooks).

```bash
(
  read -r -s -p 'Render Deploy Hook URL: ' RENDER_DEPLOY_HOOK_URL || exit 1
  printf '\n'
  export RENDER_DEPLOY_HOOK_URL
  make deploy
)
```

`make deploy` завершается после принятия запроса на выкладку. Дождитесь успешного деплоя в **Events** сервиса, затем выполните `make smoke`. Проверка по умолчанию использует `https://quotes-scraper-web.onrender.com` и общий тайм-аут 180 секунд. Она отправляет `https://quotes.toscrape.com/scroll`, опрашивает статус по полученному `job_id` и проверяет непустой результат с цитатами. Ошибка HTTP, статус `failed`, невалидный результат или истечение тайм-аута дают ненулевой код завершения.

Для проверки локальных контейнеров выполните `make smoke API_URL=http://127.0.0.1:8000`. Увеличить общий тайм-аут можно командой `make smoke SMOKE_TIMEOUT=360`.

### Проверка первого деплоя

1. Откройте `/health` на публичном адресе и проверьте ответ `200` с `{"status":"ok"}`. Это подтверждает доступность API. На Free после простоя первый запрос может ждать пробуждения около минуты. [Ограничения Render Free](https://render.com/docs/free).
2. Откройте `/docs`. В Swagger UI выполните `POST /jobs` с телом `{"url":"https://quotes.toscrape.com/scroll"}`. Ожидается `202` и `job_id`. Повторяйте `GET /jobs/{job_id}` с этим идентификатором раз в несколько секунд. При `done` выполните `GET /jobs/{job_id}/result` и проверьте массив цитат. При `failed` посмотрите поле `error` и журналы.
3. Проверьте CORS отдельным preflight-запросом. Swagger UI открыт на домене API и сам эту настройку не проверяет. Если адрес Web изменился, обновите `API_URL`. Ожидаются `200` и заголовок `Access-Control-Allow-Origin: https://litau-vladislav.github.io`. Повторите запрос с `Origin: https://example.com` и проверьте, что заголовок `Access-Control-Allow-Origin` отсутствует.

   ```bash
   API_URL=https://quotes-scraper-web.onrender.com
   curl -i -X OPTIONS "${API_URL}/jobs" \
     -H 'Origin: https://litau-vladislav.github.io' \
     -H 'Access-Control-Request-Method: POST' \
     -H 'Access-Control-Request-Headers: content-type'
   ```

4. Если сборка или проверка `/health` не проходит, откройте **Events** и журнал конкретного деплоя. В **Logs** Web проверьте запуск процессов Supervisor `api` и `worker`. При ответе `503` проверьте состояние Key Value и ссылку `REDIS_URL` в Dashboard. Если задача зависла или завершилась с ошибкой, ищите её `job_id` в журнале воркера. [Журналы Render](https://render.com/docs/logging).

В первом деплое preflight подтвердил доступ с `https://litau-vladislav.github.io` и отсутствие разрешающего заголовка для постороннего origin.

## Локальный запуск

Из корня проекта с локальным Docker Engine и Docker Compose v2 выполните:

```bash
make install
make dev
```

Откройте `http://localhost:5173`. Нажатие `Ctrl+C` останавливает Vite. Для остановки контейнеров выполните `make dev-stop`. Команда `make dev-backend` запускает только контейнеры, поэтому подходит для проверки API из терминала.

`make dev-config` выводит итоговую конфигурацию [локального Compose](deploy/compose.dev.yaml), а `make dev-ps` показывает состояние контейнеров. Compose собирает образ Web, загружая зависимости и Chromium при первой сборке. Он ждёт ответа `PONG` от Valkey перед запуском Web, затем ответа от `/health`. После этого [проверка готовности](deploy/check_dev.py) ждёт состояния `RUNNING` у обоих процессов Supervisor, `api` и `worker`, и отправляет `PING` из Web по настроенному `REDIS_URL`. Если проверка не проходит, `make dev` возвращает ненулевой код.

`make dev-ready` повторяет проверку процессов и подключения к Valkey. Она подтверждает состояние на момент запуска команды. `/health` проверяет доступность API, а успешное выполнение задания через очередь и Chromium проверяется HTTP-сценарием ниже. Для диагностики выполните `make dev-status`, чтобы увидеть состояния процессов, и `make dev-logs`, чтобы посмотреть журналы. Выйти из просмотра журналов можно через `Ctrl+C`.

Команды используют отдельный проект Compose `quotes-cloud-dev` и `--env-file /dev/null`. API доступен на `http://127.0.0.1:8000`, для React разрешён CORS origin `http://localhost:5173`. Valkey 8 доступен Web по адресу `redis://valkey:6379/0` через внутреннюю сеть Compose. Web также подключён к основной сети, через которую Chromium загружает страницу с цитатами. Контейнер Valkey без опубликованного порта может работать рядом с `quotes-valkey-integration`.

Valkey использует `maxmemory 25mb` и `maxmemory-policy noeviction`. При исчерпании лимита Valkey отклоняет записи, требующие дополнительной памяти. Данные тестового запуска находятся в памяти. Остановка или перезапуск Valkey удаляет задания и результаты, как и перезапуск бесплатного экземпляра Render Key Value. `make dev-stop` останавливает оба контейнера и сохраняет их для следующего запуска.

### Проверка HTTP

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/docs

JOB_ID=$(curl -fsS --max-time 10 http://127.0.0.1:8000/jobs \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://quotes.toscrape.com/scroll"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["job_id"])')
curl -fsS "http://127.0.0.1:8000/jobs/${JOB_ID}"
```

Для `/health` ожидается `{"status":"ok"}`, для `/docs` — `200` и открывающийся в браузере Swagger UI. `POST /jobs` возвращает `202` с идентификатором. Пока статус `queued` или `running`, повторяйте последний запрос через несколько секунд. При `failed` посмотрите поле `error` и журналы. При `done` получите массив цитат:

```bash
curl -fsS "http://127.0.0.1:8000/jobs/${JOB_ID}/result"
```

### Проверка восстановления после остановки Web

[Опыты с отказами](docs/fault-tolerance.md) отдельно описывают перезапуски процессов, повторную доставку, сбой скрапера и деплой с сохранением результата.

После получения результата оставьте тот же `JOB_ID` в терминале и перезапустите только Web. Valkey должен продолжать работать.

```bash
make dev-stop DEV_SERVICE=web
make dev-backend
make dev-status
curl -fsS "http://127.0.0.1:8000/jobs/${JOB_ID}"
curl -fsS "http://127.0.0.1:8000/jobs/${JOB_ID}/result"
```

Ожидаются оба процесса в `RUNNING`, статус `done` и прежний JSON результата. Если остановить Web во время обработки, проверьте, что тот же `job_id` достигает финального статуса. Воркер может повторно забрать неподтверждённое сообщение через 180 секунд с последней доставки.

Скрапер с Chromium запускается в отдельной сессии, поэтому сигнал группе воркера от Supervisor её не охватывает. При штатном `SIGTERM` воркер сам завершает группу скрапера. Если воркер получил `SIGKILL`, его очистка не выполняется. Дочерний Python-процесс ограничен собственным таймером в 155 секунд, а его потомки Chromium могут остаться до остановки Web. После аварийного перезапуска только воркера проверьте, что задание восстанавливается по тому же идентификатору. Когда новых сборов нет, проверьте список процессов Web на оставшиеся процессы Chromium:

```bash
make dev-top
```

### Проверка ресурсных лимитов

Web по умолчанию использует общий лимит в 0,1 CPU и 512 МиБ для API, воркера и Chromium. Для проверки конфигурации и наблюдения за нагрузкой выполните из второго терминала во время обработки задания:

```bash
make dev-limits
make dev-stats
```

`make dev-limits` должен показать `NanoCpus=100000000 Memory=536870912 MemorySwap=536870912`. Равные значения лимита памяти и суммы памяти со swap задают нулевой лимит swap. `make dev-stats` показывает одно измерение текущей нагрузки, поэтому повторите его, пока статус задания `running`.

## Веб-интерфейс

Клиент использует React, TypeScript и Vite. После `make dev` откройте `http://localhost:5173` и отправьте `https://quotes.toscrape.com/scroll`. Этот адрес интерфейса соответствует разрешённому CORS origin. Vite завершает запуск с ошибкой, если порт 5173 занят. В режиме разработки браузер обращается к `http://127.0.0.1:8000` по умолчанию.

```text
Форма → POST /jobs → 202 + job_id
      → GET /jobs/{job_id} → queued / running → следующий опрос через 3 с
                         ├→ done → GET /jobs/{job_id}/result → список цитат
                         └→ failed → сообщение и возможность повторить
```

Отсчёт общего тайм-аута в 6 минут начинается при отправке формы. Он охватывает очередь, сбор и все HTTP-запросы, включая загрузку результата. Когда время истекает, браузер отменяет активный запрос и прекращает опрос. Задание, уже записанное API, продолжает обрабатываться воркером.

Для локальной проверки логики выполните `make test-frontend`. Тесты подменяют `fetch` и таймеры. Они проверяют порядок запросов, отсутствие перекрытия опроса, остановку при ошибке скрапера и отмену при общем тайм-ауте.

Для сборки укажите публичный HTTPS-адрес API через переменную окружения процесса. Vite читает адрес во время сборки, включая его в JavaScript, который получит браузер. Используйте здесь только публичный адрес API. Vite настроен с `envDir: false`, поэтому файлы `.env` для этой цели не используются.

```bash
VITE_API_URL=https://api.example.com npm --userconfig=/dev/null --prefix frontend run build
```

Замените `https://api.example.com` фактическим адресом. Команда проверяет типы и создаёт `frontend/dist/` со ссылками на ресурсы под `/DevOps/` для публикации на GitHub Pages. У API для этого сайта должен быть разрешён origin `https://litau-vladislav.github.io`.

### Публикация на GitHub Pages

Настройте репозиторий `Litau-Vladislav/DevOps` перед первым push с workflow в ветку `feat/cloud-async-service`. [Файл workflow](.github/workflows/pages.yml).

1. В **Settings → Pages → Build and deployment → Source** выберите **GitHub Actions**. [Источник публикации GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site).
2. Откройте **Settings → Secrets and variables → Actions → Variables → New repository variable**. Создайте `VITE_API_URL` со значением `https://quotes-scraper-web.onrender.com`. Workflow берёт адрес из `vars.VITE_API_URL` и передаёт его в сборку Vite. Этот адрес попадает в публичный JavaScript. После изменения адреса нужна новая сборка и публикация. [Переменные GitHub Actions](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables#creating-configuration-variables-for-a-repository).
3. Если правила среды `github-pages` ограничивают ветки, откройте **Settings → Environments → github-pages → Deployment branches and tags**. В режиме **Selected branches and tags** добавьте правило типа **Branch** с именем `feat/cloud-async-service`. Если среда ещё не появилась, GitHub создаст её при первом запуске задания публикации. При отказе по правилу ветки настройте среду и повторите запуск. [Настройка среды деплоя](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments).

Workflow запускается при push в `feat/cloud-async-service`, если изменились файлы в `frontend/` или `.github/workflows/pages.yml`. Он запускает тесты, проверяет типы, собирает `frontend/dist/` и публикует его через среду `github-pages`. Когда файл workflow появится в ветке по умолчанию, будет доступен ручной запуск. В **Actions → Публикация frontend на GitHub Pages → Run workflow** выберите `feat/cloud-async-service` и запустите workflow. [Ручной запуск workflow](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).

После успешной сборки и публикации откройте адрес из задания деплоя в **Actions** и сверьте его с ожидаемым адресом. [Сайт проекта](https://litau-vladislav.github.io/DevOps/).

Отправьте через форму `https://quotes.toscrape.com/scroll`. В браузере во вкладке **Network** проверьте `POST /jobs` со статусом `202`, запросы `GET /jobs/{job_id}` и итоговый `GET /jobs/{job_id}/result` к API на Render. После `done` должны отобразиться цитаты без перезагрузки страницы.

## HTTP API

[FastAPI](src/api.py) использует функцию `submit_job` из [src/jobs.py](src/jobs.py). Она принимает `https://quotes.toscrape.com/scroll` с необязательным завершающим слешем. После записи Hash и публикации идентификатора в Stream API возвращает управление клиенту, а отдельный Worker забирает задание.

| Запрос | Успешный ответ |
| --- | --- |
| `POST /jobs` с JSON `{"url":"https://quotes.toscrape.com/scroll"}` | `202` и объект с полем `job_id` |
| `GET /jobs/{job_id}` | `200` и объект с полями `job_id`, `status` и полем `error` при `failed`. Статусы — `queued`, `running`, `done`, `failed` |
| `GET /jobs/{job_id}/result` | `200` и JSON-массив цитат с полями `text`, `author`, `tags` при `done` |
| `GET /health` | `200` и `{"status":"ok"}`. Проверяет процесс API независимо от Redis |

Ошибки API возвращаются строкой в поле `detail`. Тело запроса, которое сервер не может прочитать, например из-за неверной кодировки при передаче JSON, даёт `400`. Синтаксически некорректный JSON или ошибка валидации поля `url` либо `job_id` даёт `422`. Отсутствующее или истёкшее задание даёт `404`. Запрос результата для `queued`, `running` или `failed` возвращает `409`. Ошибка обращения к хранилищу даёт `503`. Если `REDIS_URL` задан неверно, создание клиента может завершиться с `503` ещё до валидации полей запроса.

Для локального запуска с подготовленным Python-окружением выполните из корня проекта `uvicorn --app-dir src api:app`. Адрес API по умолчанию — `http://127.0.0.1:8000`. Для сквозного сценария задайте один тестовый `REDIS_URL` в окружении API и отдельно запущенного Worker. `FRONTEND_ORIGIN` определяет единственный разрешённый CORS origin. Значение по умолчанию — `https://litau-vladislav.github.io`. Указывайте схему, домен и порт, если он нестандартный, без пути и завершающего слеша.

Для проверки очереди через CLI с доступными Redis и Worker выполните из корня проекта `python3 src/jobs.py send quotes-01 https://quotes.toscrape.com/scroll`, затем `python3 src/jobs.py verify quotes-01 200`. Перед запуском укажите тестовый `REDIS_URL`. Первая команда печатает идентификатор задания, вторая выводит JSON при успехе и завершится с ошибкой при `failed` или истечении времени ожидания. CLI также принимает встроенную HTML-фикстуру по адресу `file:///app/src/fixtures/quotes.html` для локальных проверок.

Команда `verify` проверяет оставшееся время после каждого ответа Redis и перед выводом результата. Синхронный вызов Redis может вернуть управление позже дедлайна. Для подключения установлен тайм-аут 3 секунды, для операций сокета — 5 секунд. Если ответ пришёл после дедлайна, CLI завершится с ошибкой тайм-аута.

Скрапер внутри одной попытки повторяет загрузку страницы при временных сетевых ошибках. Worker выделяет на сбор 150 секунд, включая запуск браузера. Ошибка сбора или превышение этого времени сохраняется как `failed`. Если Worker прервали до сохранения, сообщение остаётся pending, и следующий Worker может забрать его через `XAUTOCLAIM` спустя 180 секунд с последней доставки. После трёх прерванных попыток Worker фиксирует `failed`. При прерывании между записью финального статуса и подтверждением повторная доставка проверяет Hash и подтверждает сообщение без запуска браузера.

Если родительский процесс аварийно завершится во время сбора, дочерний процесс остановится по собственному системному таймеру через 155 секунд после его установки. Повреждённый Hash оставляет сообщение pending для ручной диагностики. Завершившиеся задания хранятся 24 часа, максимальный размер сохранённого JSON — 256 КиБ.

Для диагностики повреждённой записи выполните только команды чтения в нужной БД Redis.

1. Найдите идентификатор сообщения через `XPENDING jobs scrapers - + 10`. Подставьте его в обе границы `XRANGE jobs <message_id> <message_id>` и возьмите `job_id` из сообщения.
2. Проверьте `TYPE job:<job_id>`. Если это `hash`, выполните `HMGET job:<job_id> status attempts created_at started_at finished_at`.
3. Для разбора зафиксируйте `message_id`, `job_id`, тип ключа и отсутствующие или некорректные поля. Содержимое задания и полные ответы Redis оставьте в закрытой сессии диагностики. Сообщение должно остаться pending до разбора без ручного `XACK`.

## Локальные тесты и CI

После `make install` выполните `make test` из корня проекта. Для Python-тестов Make использует `.venv/bin/python`, если он есть, или `python3`. Чтобы явно выбрать интерпретатор, укажите, например, `make test PYTHON=python3`.

Базовым unit-тестам достаточно стандартной библиотеки Python 3.11 или новее. Для HTTP-тестов нужны основные зависимости FastAPI и redis-py, а также HTTPX из группы `dev`. Если в выбранном окружении отсутствует любая из этих библиотек, локальный запуск отмечает модуль HTTP-тестов как пропущенный. HTTP-тесты используют подмену Redis и запускаются без Chromium.

`make test-integration` запускает отдельные проверки хранилища и очереди с `TEST_LOCAL_REDIS=1`. Для локального запуска нужен тестовый экземпляр Redis или Valkey на `127.0.0.1:6379` с выделенной БД 15.

`make ci` запускает Python-тесты, проверяет импорт `fastapi.testclient`, `httpx` и `redis`, YAML в `.github/workflows/cloud-ci.yml`, `.github/workflows/pages.yml`, `deploy/compose.dev.yaml` и `render.yaml`, конфигурацию локального Compose и актуальность `uv.lock`. Для запуска нужны зависимости из `make install`, Docker Compose v2 и uv версии 0.13.15 или новее. Проверки Ansible входят в [CI сценария Ubuntu VM](docs/ubuntu-vm.md#проверки-ci).

[Облачный workflow](.github/workflows/cloud-ci.yml) запускается при push в `main` или `feat/cloud-async-service` и при pull request в `main`. Он синхронизирует зависимости Python перед `make ci`. Отдельная задача workflow поднимает тестовый Valkey 8 и запускает `make test-integration`. [Workflow Pages](.github/workflows/pages.yml) запускает frontend-тесты и проверяет типы при сборке.
