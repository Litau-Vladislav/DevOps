IMAGE := quotes-scraper:latest
COMPOSE := docker compose
FLOCI_URL := http://localhost:4566

.PHONY: build run clean ci

# Build the production image using Docker BuildKit.
build:
	DOCKER_BUILDKIT=1 docker build -t "$(IMAGE)" .

# Build the image if needed, then run the scraper.
# The output directory is mounted from the host.
run: build
	mkdir -p out
	docker run --rm --init \
		--volume "$(CURDIR)/out:/out" \
		"$(IMAGE)"

# Remove the image and generated output.
# Keep Docker's build cache for future builds.
clean:
	@docker image rm -f "$(IMAGE)" >/dev/null 2>&1 || true
	rm -rf out

# Run the scraper and validate its JSON output.
ci: run
	python3 -c 'import json; from pathlib import Path; p = Path("out/result.json"); assert p.is_file() and p.stat().st_size > 0, "result.json is missing or empty"; data = json.loads(p.read_text(encoding="utf-8")); assert isinstance(data, list) and data, "JSON must contain a non-empty list"; required = {"text", "author", "tags"}; assert all(isinstance(item, dict) and required <= item.keys() for item in data), "Invalid quote structure"; print(f"Validated {len(data)} quotes")'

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