#!/usr/bin/env python3
import json
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(timezone_id="Asia/Kathmandu", locale="en-GB")
    page.goto("https://fotmob.com", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(4000)

    samples = page.evaluate("""() => {
        return Array.from(document.querySelectorAll('a[href*="/matches/"]')).slice(0, 5).map(a => ({
            href: a.getAttribute('href'),
            text: a.innerText,
            imgs: Array.from(a.querySelectorAll('img')).map(i => i.src)
        }));
    }""")
    print(json.dumps(samples, indent=2))
    browser.close()
