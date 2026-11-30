IMAGE := quotes-scraper:latest
COMPOSE := docker compose
FLOCI_URL := http://localhost:4566
TF_IMAGE := hashicorp/terraform:1.9.8
TF_DIR := infra
TF_NETWORK := quotes-net
TF_INIT_NETWORK := host
TF_ENDPOINT := http://floci:4566
TF_USER := $(shell id -u):$(shell id -g)
TF_PLUGIN_DIR := .tf-plugins
TF_PROVIDER_VERSION := 6.68.0
TF_PROVIDER_MIRROR := https://hashicorp-releases.yandexcloud.net
TF_PROVIDER_PATH := registry.terraform.io/hashicorp/aws
TF_PROVIDER_ZIP := terraform-provider-aws_$(TF_PROVIDER_VERSION)_linux_amd64.zip
WORKER := quotes-worker
AWS_REGION := us-east-1
QUOTES_URL ?=
RESULT_KEY ?= result.json

# Connection parameters are passed only via environment variables.
AWS_ENV = -e AWS_ENDPOINT_URL=$(TF_ENDPOINT) \
	-e AWS_DEFAULT_REGION=$(AWS_REGION) \
	-e AWS_ACCESS_KEY_ID=test \
	-e AWS_SECRET_ACCESS_KEY=test

JOB_FLAGS = docker run --rm --network $(TF_NETWORK) $(AWS_ENV) -e RESULT_KEY="$(RESULT_KEY)"
JOB_PY = --entrypoint /app/.venv/bin/python "$(IMAGE)"

# Common part of every Terraform container run:
# - bind mount keeps state and lock file in the repo (state is gitignored)
# - --user prevents root-owned files in the mounted folder
# - HOME=/tmp gives that user a writable home
# - CHECKPOINT_DISABLE skips HashiCorp version-check network calls
TF_BASE = docker run --rm \
	--user "$(TF_USER)" \
	-e HOME=/tmp \
	-e CHECKPOINT_DISABLE=1 \
	--volume "$(CURDIR)/$(TF_DIR):/infra" \
	--workdir /infra

# Runs that talk to the cloud: attached to compose network, endpoint overridden.
TF_CLOUD = $(TF_BASE) --network $(TF_NETWORK) -e TF_VAR_endpoint_url=$(TF_ENDPOINT)

.PHONY: deploy run logs run-local stop-worker

# Build the image, ensure infrastructure exists, then (re)start the worker.
# Queue URL and bucket name come from Terraform outputs, not from hardcode.
deploy: build provision stop-worker
	@set -eu; \
	bucket=$$($(TF_CLOUD) "$(TF_IMAGE)" output -raw bucket_name); \
	queue=$$($(TF_CLOUD) "$(TF_IMAGE)" output -raw queue_url); \
	queue="$(TF_ENDPOINT)/$${queue#*://*/}"; \
	echo "Worker polls $$queue and writes to s3://$$bucket"; \
	docker run -d --init --name $(WORKER) \
		--network $(TF_NETWORK) \
		$(AWS_ENV) \
		-e QUEUE_URL="$$queue" \
		-e BUCKET_NAME="$$bucket" \
		-e QUOTES_URL="$(QUOTES_URL)" \
		"$(IMAGE)"

run: deploy
	@set -eu; \
	bucket=$$($(TF_CLOUD) "$(TF_IMAGE)" output -raw bucket_name); \
	queue=$$($(TF_CLOUD) "$(TF_IMAGE)" output -raw queue_url); \
	queue="$(TF_ENDPOINT)/$${queue#*://*/}"; \
	$(JOB_FLAGS) -e QUEUE_URL="$$queue" -e BUCKET_NAME="$$bucket" \
		$(JOB_PY) src/jobs.py send; \
	$(JOB_FLAGS) -e QUEUE_URL="$$queue" -e BUCKET_NAME="$$bucket" \
	$(JOB_PY) src/jobs.py verify || { \
		result=$$?; \
		docker logs --tail 50 $(WORKER) >&2 || true; \
		exit "$$result"; \
	}

# Show what the worker is doing.
logs:
	@docker logs --tail 50 $(WORKER)

run-local: build
	mkdir -p out
	docker run --rm --init \
		--volume "$(CURDIR)/out:/out" \
		"$(IMAGE)"

stop-worker:
	@set -eu; \
	worker_id=$$(docker container ls -aq --filter 'name=^/$(WORKER)$$'); \
	if [ -n "$$worker_id" ]; then docker rm -f "$$worker_id"; fi

.PHONY: tf-status tf-mirror tf-reset

# Show what is actually on disk: lock file vs provider binary vs mirror.
tf-status:
	@echo "--- infra ---"
	@ls -la $(TF_DIR)
	@echo "--- provider binaries ---"
	@find $(TF_DIR)/.terraform -name 'terraform-provider-*' -type f 2>/dev/null || true
	@echo "--- local mirror ---"
	@ls -la $(TF_PLUGIN_DIR) 2>/dev/null || echo "(mirror is empty)"

tf-mirror:
	mkdir -p "$(TF_PLUGIN_DIR)/$(TF_PROVIDER_PATH)"
	curl -fL --retry 3 \
		-o "$(TF_PLUGIN_DIR)/$(TF_PROVIDER_PATH)/$(TF_PROVIDER_ZIP)" \
		"$(TF_PROVIDER_MIRROR)/terraform-provider-aws/$(TF_PROVIDER_VERSION)/$(TF_PROVIDER_ZIP)"
	@ls -lh "$(TF_PLUGIN_DIR)/$(TF_PROVIDER_PATH)"

tf-reset:
	rm -rf "$(TF_DIR)/.terraform" "$(TF_DIR)/.terraform.lock.hcl"

.PHONY: build clean ci

# Build the production image using Docker BuildKit.
build:
	DOCKER_BUILDKIT=1 docker build -t "$(IMAGE)" .


clean: stop-worker
	@docker image rm -f "$(IMAGE)" >/dev/null 2>&1 || true
	rm -rf out

# Use a bundled page so the CI run is independent of the public site's availability.
ci: tf-plan
	$(MAKE) run QUOTES_URL=file:///app/src/fixtures/quotes.html RESULT_KEY=ci-result.json

.PHONY: check-network

# Check HTTPS connectivity from inside the application container.
check-network: build
	docker run --rm --init \
		--entrypoint /app/.venv/bin/python \
		"$(IMAGE)" \
		-c 'import urllib.request; url = "https://quotes.toscrape.com/scroll"; response = urllib.request.urlopen(url, timeout=20); print("HTTP status:", response.status)'



.PHONY: floci-up floci-down check-floci

# Start the local cloud and wait until it accepts HTTP requests.
floci-up:
	$(COMPOSE) up -d
	@echo "Waiting for Floci at $(FLOCI_URL) ..."
	@for i in $$(seq 1 30); do \
		if curl -s -o /dev/null "$(FLOCI_URL)/"; then \
			echo "Floci is ready"; \
			exit 0; \
		fi; \
		sleep 1; \
	done; \
	echo "ERROR: Floci is not ready after 30s"; \
	exit 1

# Stop the local cloud. Safe to run when nothing is running.
floci-down:
	$(COMPOSE) down

# Smoke check: ask SQS for the queue list via the AWS wire protocol.
check-floci: floci-up
	@curl -s "$(FLOCI_URL)/?Action=ListQueues"; echo

.PHONY: check-tf-network tf-init tf-fmt tf-check tf-plan provision destroy

check-tf-network:
	@curl -fsSL -o /dev/null \
		-w "mirror HTTP status: %{http_code}\nfinal URL: %{url_effective}\n" \
		"$(TF_PROVIDER_MIRROR)/terraform-provider-aws/$(TF_PROVIDER_VERSION)/terraform-provider-aws_$(TF_PROVIDER_VERSION)_SHA256SUMS"

tf-init:
	@if find "$(TF_DIR)/.terraform/providers" -name 'terraform-provider-*' -type f 2>/dev/null | grep -q .; then \
		echo "Terraform: provider already installed, skipping init"; \
	elif [ -d "$(TF_PLUGIN_DIR)" ] && find "$(TF_PLUGIN_DIR)" -name '*.zip' 2>/dev/null | grep -q .; then \
		echo "Terraform: initializing offline from local mirror"; \
		$(TF_BASE) --volume "$(CURDIR)/$(TF_PLUGIN_DIR):/plugins:ro" \
			"$(TF_IMAGE)" init -input=false -plugin-dir=/plugins; \
	else \
		echo "Terraform: initializing from registry (internet required)"; \
		$(TF_BASE) --network $(TF_INIT_NETWORK) "$(TF_IMAGE)" init -input=false; \
	fi

# Format .tf files in place.
tf-fmt:
	$(TF_BASE) "$(TF_IMAGE)" fmt -recursive

tf-check: tf-init
	$(TF_BASE) "$(TF_IMAGE)" fmt -check -recursive
	$(TF_BASE) "$(TF_IMAGE)" validate

tf-plan: tf-check floci-up
	$(TF_CLOUD) "$(TF_IMAGE)" plan -input=false

# Start the local cloud, then create/refresh bucket + queue.
# Second run must print "No changes" - that is the required idempotency.
provision: floci-up tf-init
	$(TF_CLOUD) "$(TF_IMAGE)" apply -auto-approve -input=false

# Delete Terraform resources, then stop the cloud.
# Floci is started first because Terraform needs the API to delete things.
# With an empty state destroy is a no-op, so the second run also succeeds.
destroy: stop-worker floci-up tf-init
	$(TF_CLOUD) "$(TF_IMAGE)" destroy -auto-approve -input=false
	$(COMPOSE) down

.PHONY: lock sync check-deps

# Regenerate uv.lock after changing dependencies in pyproject.toml.
lock:
	uv lock

# Install dependencies locally for development.
sync:
	uv sync --locked

check-deps: build
	docker run --rm --entrypoint /app/.venv/bin/python "$(IMAGE)" \
		-c 'import boto3; print("boto3", boto3.__version__)'
