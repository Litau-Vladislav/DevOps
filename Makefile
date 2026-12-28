.DEFAULT_GOAL := help
ifeq ($(origin PYTHON),undefined)
test: private PYTHON = $(or $(wildcard .venv/bin/python),python3)
endif
PYTHON ?= python3
UV ?= uv
URL ?= https://quotes.toscrape.com/scroll
VERIFY_TIMEOUT ?= 180
QUOTES_URL ?= https://quotes.toscrape.com/scroll
OUTPUT_FILE ?= out/result.json
export URL JOB_ID VERIFY_TIMEOUT QUOTES_URL OUTPUT_FILE

ANSIBLE_DIR := $(CURDIR)/infra/ansible
export ANSIBLE_CONFIG := $(ANSIBLE_DIR)/ansible.cfg
PLAYBOOKS := $(wildcard infra/ansible/playbooks/*.yml)
DEV_COMPOSE := docker compose --env-file /dev/null --project-name quotes-cloud-dev -f deploy/compose.dev.yaml

.PHONY: help setup provision deploy run verify fault-test destroy ci test run-local
.PHONY: dev dev-config dev-ps dev-logs dev-status dev-ready dev-top dev-stats dev-limits dev-stop

help:
	@printf '%s\n' 'make dev         собрать и запустить локальные API, воркер и Valkey' \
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
		'make deploy      собрать и запустить сервисы' \
		'make run         отправить одно задание' \
		'make verify      проверить последний или указанный JOB_ID' \
		'make fault-test  проверить восстановление воркера' \
		'make destroy     удалить VM лабораторной и её локальные данные' \
		'make ci          выполнить проверки без VM' \
		'make test        запустить локальные unit-тесты' \
		'make run-local   собрать цитаты без VM и Redis'

dev-config:
	$(DEV_COMPOSE) config

dev:
	$(DEV_COMPOSE) up --build --detach --wait --wait-timeout 120
	$(DEV_COMPOSE) exec -T -e PYTHONPATH=/app/src web python -B - < deploy/check_dev.py

dev-ps:
	$(DEV_COMPOSE) ps -a

dev-logs:
	$(DEV_COMPOSE) logs --follow --tail=100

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
		test -n "$$container_id" || { printf '%s\n' 'Сначала запустите make dev.' >&2; exit 1; }; \
		docker inspect --format 'NanoCpus={{.HostConfig.NanoCpus}} Memory={{.HostConfig.Memory}} MemorySwap={{.HostConfig.MemorySwap}}' "$$container_id"

dev-stop:
	$(DEV_COMPOSE) stop $(DEV_SERVICE)

setup:
	ansible-galaxy collection install -r infra/ansible/requirements.yml

provision deploy run verify fault-test destroy:
	$(PYTHON) infra/lab.py $@

test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -v

run-local:
	$(UV) sync --locked
	$(UV) run --locked --no-sync playwright install chromium
	$(UV) run --locked --no-sync python src/scraper.py

ci: setup test
	yamllint .github/workflows infra/cloud-init.yaml infra/ansible deploy/compose.yaml
	ansible-lint $(PLAYBOOKS)
	@set -eu; for playbook in $(PLAYBOOKS); do \
		ansible-playbook -i infra/ansible/inventories/hosts.example.yml --syntax-check "$$playbook"; \
	done
	docker compose -f deploy/compose.yaml config --quiet
	$(UV) lock --check
