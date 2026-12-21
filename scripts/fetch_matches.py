#!/usr/bin/env python3
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(timezone_id="Asia/Kathmandu")

    # Log every API/JSON network URL FotMob calls
    page.on("response", lambda r: print(f"[{r.status}] {r.url}") if "api" in r.url or "json" in r.url else None)

    page.goto("https://fotmob.com", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(5000)

    print("TITLE:", page.title())
    print("MATCH LINKS FOUND:", page.locator('a[href*="/matches/"]').count())
    print("BODY TEXT SAMPLE:", page.inner_text("body")[:500].replace("\n", " | "))
    browser.close()
