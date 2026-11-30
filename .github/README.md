# Quotes Scraper

A Python scraper using Playwright and Chromium. It collects quotes, authors,
and tags from https://quotes.toscrape.com/scroll. In worker mode, it receives
jobs from SQS and saves JSON to S3. A job is removed from SQS after its result
has been written successfully. Both services run in the local Floci emulator.

## Local development

Requirements:
- Python 3.11 or newer
- uv
- Make
- Docker Engine with BuildKit support
- Docker Compose

Install Python dependencies:

```bash
uv sync --locked
```

Run the Docker and Terraform workflow through Make from the repository root.

| Command | What it does |
| --- | --- |
| `make build` | Builds the scraper image. |
| `make provision` | Starts Floci and uses Terraform to create the local S3 bucket and SQS queue. Run it twice to verify that Terraform reports no changes on the second run. |
| `make deploy` | Builds the image, provisions resources, and starts the worker. It passes the queue URL and bucket name from Terraform outputs as environment variables. |
| `make run` | Deploys the worker, sends one job, checks the resulting JSON in S3, and waits for the queue to empty. |
| `make ci` | Checks Terraform formatting and validity, runs a Terraform plan, then exercises Playwright, SQS, and S3 using a bundled HTML fixture. The result is stored at `ci-result.json`. |
| `make destroy` | Stops the worker, deletes the local SQS queue and S3 bucket including its objects, and stops Floci. It can be run again after the resources are gone. |
| `make clean` | Removes the worker container, scraper image, and local `out/` directory. |

Use `make logs` to inspect the worker or `make run-local` to run the scraper
without Floci and write `out/result.json`.

`make run` uses the public quotes site and writes `result.json` to S3. Run
the CI check against an empty test queue so previous jobs cannot affect it.

Terraform initialization needs access to the provider registry on the first
run. If the registry is unavailable, `make tf-mirror` downloads the pinned
Linux AMD64 provider into the local mirror used by `make tf-init`.
