.DEFAULT_GOAL := help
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

.PHONY: help setup provision deploy run verify fault-test destroy ci test run-local

help:
	@printf '%s\n' 'make setup       установить коллекции Ansible' \
		'make provision   создать и настроить VM' \
		'make deploy      собрать и запустить сервисы' \
		'make run         отправить одно задание' \
		'make verify      проверить последний или указанный JOB_ID' \
		'make fault-test  проверить восстановление воркера' \
		'make destroy     удалить VM лабораторной и её локальные данные' \
		'make ci          выполнить проверки без VM' \
		'make test        запустить локальные unit-тесты' \
		'make run-local   собрать цитаты без VM и Redis'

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
