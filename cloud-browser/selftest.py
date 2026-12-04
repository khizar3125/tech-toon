#!/usr/bin/env python3
"""End-to-end self-test: connect to Chrome through the public tunnel over CDP."""

import os
import sys

from playwright.sync_api import sync_playwright

BASE = os.environ["CB_URL"]
TOKEN = os.environ["CB_TOKEN"]


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(BASE, headers={"X-CB-Token": TOKEN})
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://example.com", wait_until="domcontentloaded", timeout=60000)
        title = page.title()
        page.screenshot(path="selftest.png", full_page=True)
        print(f"SELFTEST_OK title={title!r} url={page.url}")
        browser.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"SELFTEST_FAILED {exc}")
        sys.exit(1)
