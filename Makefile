.DEFAULT_GOAL := help
ifeq ($(origin PYTHON),undefined)
ci test-python test-integration lint smoke deploy: private PYTHON = $(or $(wildcard .venv/bin/python),python3)
endif
PYTHON ?= python3
UV ?= uv
NPM ?= npm
YAMLLINT ?= $(or $(firstword $(wildcard .venv/bin/yamllint .venv-devops/bin/yamllint)),yamllint)
API_URL ?= https://quotes-scraper-web.onrender.com
SMOKE_TIMEOUT ?= 180
URL ?= https://quotes.toscrape.com/scroll
VERIFY_TIMEOUT ?= 180
QUOTES_URL ?= https://quotes.toscrape.com/scroll
OUTPUT_FILE ?= out/result.json
export URL JOB_ID VERIFY_TIMEOUT QUOTES_URL OUTPUT_FILE API_URL SMOKE_TIMEOUT

ANSIBLE_DIR := $(CURDIR)/infra/ansible
export ANSIBLE_CONFIG := $(ANSIBLE_DIR)/ansible.cfg
PLAYBOOKS := $(wildcard infra/ansible/playbooks/*.yml)
DEV_COMPOSE := docker compose --env-file /dev/null --project-name quotes-cloud-dev -f deploy/compose.dev.yaml
FRONTEND_NPM := $(NPM) --userconfig=/dev/null --prefix frontend

.PHONY: help install dev lint test test-python test-frontend test-integration deploy smoke logs clean
.PHONY: setup provision vm-deploy run verify fault-test destroy ci vm-ci run-local
.PHONY: dev-backend dev-config dev-ps dev-logs dev-status dev-ready dev-top dev-stats dev-limits dev-stop

help:
	@printf '%s\n' 'make install     установить зависимости Python и frontend по lock-файлам' \
		'make dev         запустить API, воркер, Valkey и Vite' \
		'make lint        проверить YAML, синтаксис Python и типы TypeScript' \
		'make test        запустить unit-тесты Python и frontend' \
		'make test-integration проверить Redis Streams и Lua на тестовой БД 15' \
		'make deploy      запросить развёртывание API через Render Deploy Hook' \
		'make smoke       проверить полный HTTP-сценарий (API_URL, SMOKE_TIMEOUT)' \
		'make logs        смотреть журналы локальных сервисов' \
		'make clean       удалить сборку frontend и кэш байткода Python' \
		'make dev-backend собрать и запустить локальные API, воркер и Valkey' \
		'make dev-config  вывести итоговую конфигурацию локального Compose' \
		'make dev-ps      показать состояние локальных контейнеров' \
		'make dev-logs    смотреть журналы локальных сервисов' \
		'make dev-status  показать состояние API и воркера в Supervisor' \
		'make dev-ready   проверить запуск обоих процессов и доступ Web к Valkey' \
		'make dev-top     показать процессы Web-контейнера' \
		'make dev-stats   показать текущую нагрузку Web-контейнера' \
		'make dev-limits  показать лимиты Web-контейнера' \
		'make dev-stop    остановить локальные сервисы (DEV_SERVICE=web только Web)' \
		'make setup       установить коллекции Ansible' \
		'make provision   создать и настроить VM' \
		'make vm-deploy   собрать и запустить сервисы на VM' \
		'make run         отправить одно задание' \
		'make verify      проверить последний или указанный JOB_ID' \
		'make fault-test  проверить восстановление воркера' \
		'make destroy     удалить VM лабораторной и её локальные данные' \
		'make ci          проверить облачный backend без развёртывания' \
		'make vm-ci       проверить Ansible и конфигурацию VM без развёртывания' \
		'make run-local   собрать цитаты без VM и Redis'

install:
	$(UV) sync --locked --group dev
	$(FRONTEND_NPM) ci --no-audit --no-fund

dev-config:
	$(DEV_COMPOSE) config

dev: dev-backend
	$(FRONTEND_NPM) run dev

dev-backend:
	$(DEV_COMPOSE) up --build --detach --wait --wait-timeout 120
	$(DEV_COMPOSE) exec -T -e PYTHONPATH=/app/src web python -B - < deploy/check_dev.py

dev-ps:
	$(DEV_COMPOSE) ps -a

dev-logs:
	$(DEV_COMPOSE) logs --follow --tail=100

logs: dev-logs

dev-status:
	$(DEV_COMPOSE) exec -T web supervisorctl -c /etc/supervisor/supervisord.conf status api worker

dev-ready:
	$(DEV_COMPOSE) exec -T -e PYTHONPATH=/app/src web python -B - < deploy/check_dev.py

dev-top:
	$(DEV_COMPOSE) top web

dev-stats:
	$(DEV_COMPOSE) stats --no-stream web

dev-limits:
	@set -eu; container_id=$$($(DEV_COMPOSE) ps -q web); \
		test -n "$$container_id" || { printf '%s\n' 'Сначала запустите make dev или make dev-backend.' >&2; exit 1; }; \
		docker inspect --format 'NanoCpus={{.HostConfig.NanoCpus}} Memory={{.HostConfig.Memory}} MemorySwap={{.HostConfig.MemorySwap}}' "$$container_id"

dev-stop:
	$(DEV_COMPOSE) stop $(DEV_SERVICE)

setup:
	@attempt=1; \
	while :; do \
		status=0; \
		output=$$(ansible-galaxy collection install -r infra/ansible/requirements.yml 2>&1) || status=$$?; \
		printf '%s\n' "$$output"; \
		if [ "$$status" -eq 0 ]; then exit 0; fi; \
		if [ "$$attempt" -eq 3 ] || ! printf '%s\n' "$$output" | grep -Eq 'HTTP Code: (502|503|504)([^0-9]|$$)'; then \
			exit "$$status"; \
		fi; \
		attempt=$$((attempt + 1)); \
		printf 'Временная ошибка Ansible Galaxy. Попытка %s из 3 через 5 секунд.\n' "$$attempt" >&2; \
		sleep 5; \
	done

provision run verify fault-test destroy:
	$(PYTHON) infra/lab.py $@

vm-deploy:
	$(PYTHON) infra/lab.py deploy

deploy:
	$(PYTHON) -B deploy/render_deploy.py

smoke:
	$(PYTHON) -B -m deploy.smoke

lint:
	$(YAMLLINT) .github/workflows infra/cloud-init.yaml infra/ansible deploy/compose.yaml deploy/compose.dev.yaml render.yaml
	$(PYTHON) -B -c 'from pathlib import Path; import sys; [compile(path.read_bytes(), str(path), "exec") for directory in sys.argv[1:] for path in Path(directory).rglob("*.py")]' src tests deploy infra
	$(FRONTEND_NPM) run typecheck

test: test-python test-frontend

test-python:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -v

test-frontend:
	$(FRONTEND_NPM) test

test-integration:
	TEST_LOCAL_REDIS=1 PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p test_redis_storage.py -v

clean:
	rm -rf -- frontend/dist
	find src tests deploy infra -type d -name __pycache__ -prune -exec rm -rf -- {} +

run-local:
	$(UV) sync --locked
	$(UV) run --locked --no-sync playwright install chromium
	$(UV) run --locked --no-sync python src/scraper.py

ci: test-python
	$(PYTHON) -B -c "import fastapi.testclient, httpx, redis"
	$(YAMLLINT) .github/workflows/cloud-ci.yml .github/workflows/pages.yml deploy/compose.dev.yaml render.yaml
	$(DEV_COMPOSE) config --quiet
	$(UV) lock --check

vm-ci: setup test-python
	$(YAMLLINT) .github/workflows/ci.yml infra/cloud-init.yaml infra/ansible deploy/compose.yaml
	ansible-lint $(PLAYBOOKS)
	@set -eu; for playbook in $(PLAYBOOKS); do \
		ansible-playbook -i infra/ansible/inventories/hosts.example.yml --syntax-check "$$playbook"; \
	done
	docker compose -f deploy/compose.yaml config --quiet
	$(UV) lock --check
