#!/usr/bin/env python3
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlunparse
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"


def extract_next_data(page) -> dict | None:
    """Fallback: extracts match data embedded in Next.js __NEXT_DATA__ script tag."""
    try:
        raw = page.evaluate(
            """() => {
                const el = document.getElementById('__NEXT_DATA__');
                return el ? el.textContent : null;
            }"""
        )
        if not raw:
            return None
        parsed = json.loads(raw)
        page_props = (parsed.get("props") or {}).get("pageProps") or {}
        if "leagues" in page_props:
            return page_props
        # Check nested fallback/initialData keys used by FotMob
        for key in ("fallback", "initialData", "data"):
            val = page_props.get(key)
            if isinstance(val, dict):
                if "leagues" in val:
                    return val
                for sub_val in val.values():
                    if isinstance(sub_val, dict) and "leagues" in sub_val:
                        return sub_val
    except Exception:
        pass
    return None


def fetch_all_dates(dates: list[str]) -> dict[str, dict]:
    """Loads FotMob in stealth Chromium and extracts match payloads via API or __NEXT_DATA__."""
    results: dict[str, dict] = {}
    fotmob_host = "www." + "fotmob" + ".com"
    home_url = urlunparse(("https", fotmob_host, "/", "", "", ""))

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        context = browser.new_context(
            timezone_id=TIMEZONE,
            locale="en-US",
            viewport={"width": 1366, "height": 768},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/133.0.0.0 Safari/537.36"
            ),
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9",
                "Upgrade-Insecure-Requests": "1",
            },
        )

        # Hide webdriver flag to bypass basic bot detection
        context.add_init_script(
            """
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
            """
        )

        page = context.new_page()

        # Block only heavy binary assets; allow scripts, XHR, and stylesheets
        page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in {"image", "media", "font"}
            else route.continue_(),
        )

        def handle_response(response):
            if "/api/data/matches" in response.url and response.status == 200:
                m = re.search(r"[?&]date=(\d{8})", response.url)
                if m:
                    try:
                        results[m.group(1)] = response.json()
                    except Exception as e:
                        print(f"  [{m.group(1)}] JSON parse error: {e}", file=sys.stderr)

        page.on("response", handle_response)

        # Initial load establishes cookies and JS bundle
        try:
            resp = page.goto(home_url, wait_until="networkidle", timeout=45000)
            status = resp.status if resp else "unknown"
            title = page.title()
            print(f"Initial load: status={status}, title={title!r}")
        except Exception as e:
            print(f"Initial load warning: {e}", file=sys.stderr)

        for date_str in dates:
            if date_str in results:
                print(f"  [{date_str}] Already captured via XHR")
                continue

            date_url = urlunparse(("https", fotmob_host, "/", "", f"date={date_str}", ""))
            try:
                resp = page.goto(date_url, wait_until="networkidle", timeout=30000)
                page.wait_for_timeout(1500)

                # 1. Check if background response listener captured it
                if date_str in results:
                    print(f"  [{date_str}] Fetched via XHR")
                    continue

                # 2. Fallback: extract from __NEXT_DATA__ in HTML
                next_payload = extract_next_data(page)
                if next_payload and next_payload.get("leagues"):
                    results[date_str] = next_payload
                    print(f"  [{date_str}] Fetched via __NEXT_DATA__")
                    continue

                status = resp.status if resp else "unknown"
                print(
                    f"  [{date_str}] No match data found (status={status}, title={page.title()!r})",
                    file=sys.stderr,
                )
            except Exception as e:
                print(f"  [{date_str}] Request error: {e}", file=sys.stderr)

        browser.close()

    return results


def team_slug(name: str) -> str:
    if not name:
        return "unknown"
    return re.sub(r"[^a-z0-9]", "", name.strip().lower())


def logo_url(team_id):
    if not team_id:
        return ""
    host = "img." + "singhs.com" + ".np"
    return urlunparse(("https", host, f"/team/{team_id}.png", "", "", ""))


def logo_fallback(team_id):
    if not team_id:
        return ""
    host = "images." + "fotmob" + ".com"
    return urlunparse(("https", host, f"/image_resources/logo/teamlogo/{team_id}.png", "", "", ""))


def normalize_start(utc_time):
    if not utc_time:
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})", utc_time)
    if m:
        return m.group(1) + "Z"
    return utc_time


def transform_match(lg: dict, m: dict) -> dict:
    team1 = (m.get("home") or {}).get("name") or "TBD"
    team2 = (m.get("away") or {}).get("name") or "TBD"
    home_id = (m.get("home") or {}).get("id")
    away_id = (m.get("away") or {}).get("id")
    league = lg.get("name") or "Football"
    league_id = lg.get("primaryId") or lg.get("id")
    league_country = lg.get("ccode") or ""

    fallback_ts = datetime.fromtimestamp((m.get("timeTS") or 0) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    start = normalize_start((m.get("status") or {}).get("utcTime") or fallback_ts)
    event_id = m.get("id")

    return {
        "team1": team1,
        "team2": team2,
        "team1_logo": logo_url(home_id),
        "team1_logo_fallback": logo_fallback(home_id),
        "team2_logo": logo_url(away_id),
        "team2_logo_fallback": logo_fallback(away_id),
        "league": league,
        "league_id": league_id,
        "league_country": league_country,
        "start": start,
        "duration": 2.2,
        "event_id": event_id,
        "slug": team_slug(team1),
    }


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    local_today = now.astimezone(ZoneInfo(TIMEZONE)).date()
    cutoff_start = now - timedelta(minutes=LIVE_GRACE_MINUTES)
    cutoff_end = now + timedelta(days=FUTURE_DAYS)

    target_dates = [
        (local_today + timedelta(days=day)).strftime("%Y%m%d")
        for day in range(FUTURE_DAYS + 1)
    ]

    print(f"Fetching {len(target_dates)} days: {target_dates[0]} -> {target_dates[-1]}")
    date_payloads = fetch_all_dates(target_dates)

    if not date_payloads:
        print("All requests failed. Keeping old data file intact.", file=sys.stderr)
        sys.exit(1)

    all_matches = []
    seen_ids = set()

    for date_str in target_dates:
        data = date_payloads.get(date_str)
        if not data:
            continue

        for lg in (data.get("leagues") or []):
            for m in (lg.get("matches") or []):
                try:
                    status = m.get("status") or {}
                    if status.get("finished") or status.get("cancelled"):
                        continue

                    fallback_ts = datetime.fromtimestamp((m.get("timeTS") or 0) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
                    utc_time = status.get("utcTime") or fallback_ts
                    start_dt = datetime.strptime(utc_time[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)

                    if start_dt < cutoff_start or start_dt > cutoff_end:
                        continue

                    tm = transform_match(lg, m)
                    eid = tm["event_id"]
                    if eid is not None:
                        if eid in seen_ids:
                            continue
                        seen_ids.add(eid)
                    all_matches.append(tm)
                except Exception as e:
                    print(f"  Warning: skipping item — {e}", file=sys.stderr)

    all_matches.sort(key=lambda m: m.get("start") or "")
    OUT_FILE.write_text(json.dumps({"matches": all_matches}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nWrote {len(all_matches)} matches -> {OUT_FILE}")


if __name__ == "__main__":
    main()
