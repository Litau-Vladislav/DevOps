import json
import os
import time
from pathlib import Path

import boto3
from botocore.config import Config
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

URL = os.environ.get("QUOTES_URL") or "https://quotes.toscrape.com/scroll"
OUTPUT = Path(os.environ.get("OUTPUT_FILE", "/out/result.json"))

# Worker mode is enabled only when a queue is provided.
QUEUE_URL = os.environ.get("QUEUE_URL", "")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "")
RESULT_KEY = os.environ.get("RESULT_KEY", "result.json")
POLL_WAIT_SECONDS = int(os.environ.get("POLL_WAIT_SECONDS", "20"))
VISIBILITY_TIMEOUT = int(os.environ.get("VISIBILITY_TIMEOUT", "300"))
IDLE_TIMEOUT = int(os.environ.get("WORKER_IDLE_TIMEOUT", "0"))

PAGE_LOAD_ATTEMPTS = 3
TRANSIENT_NETWORK_ERRORS = (
    "net::ERR_TIMED_OUT",
    "net::ERR_CONNECTION_TIMED_OUT",
    "net::ERR_CONNECTION_RESET",
    "net::ERR_NETWORK_CHANGED",
)


def load_quotes_page(page: Page) -> None:
    for attempt in range(1, PAGE_LOAD_ATTEMPTS + 1):
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=30000)
            page.locator(".quote").first.wait_for(timeout=10000)
            return
        except PlaywrightError as exc:
            retryable = isinstance(exc, PlaywrightTimeoutError) or any(
                error in str(exc) for error in TRANSIENT_NETWORK_ERRORS
            )
            if not retryable or attempt == PAGE_LOAD_ATTEMPTS:
                raise
            print(
                f"Quote page load failed on attempt {attempt}/{PAGE_LOAD_ATTEMPTS}: {exc}",
                flush=True,
            )
            time.sleep(attempt)


def scrape_quotes() -> list[dict]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            load_quotes_page(page)

            previous_count = 0
            stable_rounds = 0
            for _ in range(60):
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(500)
                current_count = page.locator(".quote").count()
                if current_count == previous_count:
                    stable_rounds += 1
                else:
                    stable_rounds = 0
                if stable_rounds >= 4:
                    break
                previous_count = current_count

            quotes = []
            for item in page.locator(".quote").all():
                quotes.append(
                    {
                        "text": item.locator(".text").inner_text(),
                        "author": item.locator(".author").inner_text(),
                        "tags": item.locator(".tag").all_inner_texts(),
                    }
                )
            if not quotes:
                raise RuntimeError("No quotes were found on the page")
            return quotes
        finally:
            browser.close()


def aws_client(service: str):
    """Client that talks to Floci instead of real AWS."""
    return boto3.client(
        service,
        endpoint_url=os.environ.get("AWS_ENDPOINT_URL") or None,
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID", "test"),
        aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY", "test"),
        # Floci is reached by host name, so bucket must be a path segment,
        # not a subdomain (quotes-results.floci would not resolve).
        config=Config(s3={"addressing_style": "path"}),
    )


def result_key(message: dict) -> str:
    """Object key can be overridden by the job payload."""
    try:
        payload = json.loads(message.get("Body") or "{}")
    except json.JSONDecodeError:
        return RESULT_KEY
    if isinstance(payload, dict) and payload.get("key"):
        return str(payload["key"])
    return RESULT_KEY


def store_quotes(s3, quotes: list[dict], key: str) -> None:
    s3.put_object(
        Bucket=BUCKET_NAME,
        Key=key,
        Body=json.dumps(quotes, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    print(f"Stored {len(quotes)} quotes in s3://{BUCKET_NAME}/{key}", flush=True)


def run_worker() -> None:
    if not BUCKET_NAME:
        raise RuntimeError("BUCKET_NAME must be set when QUEUE_URL is provided")

    sqs = aws_client("sqs")
    s3 = aws_client("s3")
    print(f"Worker polling {QUEUE_URL}, results go to s3://{BUCKET_NAME}", flush=True)

    last_job_at = time.monotonic()
    while True:
        response = sqs.receive_message(
            QueueUrl=QUEUE_URL,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=POLL_WAIT_SECONDS,
            VisibilityTimeout=VISIBILITY_TIMEOUT,
        )
        messages = response.get("Messages", [])

        if not messages:
            if IDLE_TIMEOUT and time.monotonic() - last_job_at >= IDLE_TIMEOUT:
                print("Idle timeout reached, worker exiting", flush=True)
                return
            continue

        for message in messages:
            key = result_key(message)
            quotes = scrape_quotes()
            store_quotes(s3, quotes, key)
            # Acknowledge only after the result is safely stored in S3.
            # If we crash before this line, SQS redelivers the job.
            sqs.delete_message(
                QueueUrl=QUEUE_URL,
                ReceiptHandle=message["ReceiptHandle"],
            )
            print("Job done, message removed from the queue", flush=True)

        last_job_at = time.monotonic()


def run_local() -> None:
    quotes = scrape_quotes()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(quotes, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {len(quotes)} quotes to {OUTPUT}")


def main() -> None:
    if QUEUE_URL:
        run_worker()
    else:
        run_local()


if __name__ == "__main__":
    main()
