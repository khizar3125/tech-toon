#!/usr/bin/env python3
"""End-to-end self-test: connect to Chrome through the public tunnel over CDP."""

import os
import sys
import time

from playwright.sync_api import sync_playwright

BASE = os.environ["CB_URL"]
TOKEN = os.environ["CB_TOKEN"]
ATTEMPTS = int(os.environ.get("CB_ATTEMPTS", "12"))
WAIT_SECONDS = 10


def connect_and_check(p) -> None:
    browser = p.chromium.connect_over_cdp(BASE, headers={"X-CB-Token": TOKEN})
    try:
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://example.com", wait_until="domcontentloaded", timeout=60000)
        title = page.title()
        page.screenshot(path="selftest.png", full_page=True)
        print(f"SELFTEST_OK title={title!r} url={page.url}", flush=True)
    finally:
        browser.close()


def main() -> int:
    last_error = None
    with sync_playwright() as p:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                connect_and_check(p)
                return 0
            except Exception as exc:
                last_error = exc
                print(f"attempt {attempt}/{ATTEMPTS} failed: {exc}", flush=True)
                time.sleep(WAIT_SECONDS)
    print(f"SELFTEST_FAILED {last_error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
