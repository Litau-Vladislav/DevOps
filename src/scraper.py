import json
import os
import time
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

DEFAULT_URL = os.environ.get("QUOTES_URL") or "https://quotes.toscrape.com/scroll"
OUTPUT = Path(os.environ.get("OUTPUT_FILE", "/out/result.json"))

PAGE_LOAD_ATTEMPTS = 3
TRANSIENT_NETWORK_ERRORS = (
    "net::ERR_TIMED_OUT",
    "net::ERR_CONNECTION_TIMED_OUT",
    "net::ERR_CONNECTION_RESET",
    "net::ERR_NETWORK_CHANGED",
)


def load_quotes_page(page: Page, url: str) -> None:
    for attempt in range(1, PAGE_LOAD_ATTEMPTS + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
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


def scrape_quotes(url: str = DEFAULT_URL) -> list[dict]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            load_quotes_page(page, url)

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
        except PlaywrightError as error:
            raise RuntimeError(f"Не удалось собрать цитаты из {url}: {error}") from error
        finally:
            browser.close()


def run_local() -> None:
    quotes = scrape_quotes()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(quotes, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {len(quotes)} quotes to {OUTPUT}")


if __name__ == "__main__":
    run_local()
