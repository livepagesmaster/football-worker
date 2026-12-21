#!/usr/bin/env python3
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"

def get_playwright_proxy() -> dict | None:
    raw = os.environ.get("PROXY_URL", "").strip()
    if not raw or "ip:port" in raw:
        return None
    try:
        parsed = urlparse(raw)
        if not parsed.hostname or not parsed.port:
            return None
        proxy_cfg: dict = {
            "server": f"{parsed.scheme or 'http'}://{parsed.hostname}:{parsed.port}"
        }
        if parsed.username:
            proxy_cfg["username"] = parsed.username
        if parsed.password:
            proxy_cfg["password"] = parsed.password
        return proxy_cfg
    except Exception:
        return None

def find_leagues_in_obj(obj) -> list | None:
    """Recursively searches FotMob's __NEXT_DATA__ JSON for the 'leagues' match list."""
    if isinstance(obj, dict):
        if isinstance(obj.get("leagues"), list) and len(obj["leagues"]) > 0:
            first = obj["leagues"][0]
            if isinstance(first, dict) and "matches" in first:
                return obj["leagues"]
        for v in obj.values():
            found = find_leagues_in_obj(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = find_leagues_in_obj(item)
            if found:
                return found
    return None

def extract_next_data_leagues(page) -> dict | None:
    try:
        raw = page.evaluate("() => document.getElementById('__NEXT_DATA__')?.textContent || ''")
        if not raw:
            return None
        parsed = json.loads(raw)
        leagues = find_leagues_in_obj(parsed)
        if leagues:
            return {"leagues": leagues}
    except Exception:
        pass
    return None

def fetch_all_dates(dates: list[str]) -> dict[str, dict]:
    results: dict[str, dict] = {}
    fotmob_host = "www." + "fotmob" + ".com"
    home_url = urlunparse(("https", fotmob_host, "/", "", "", ""))
    proxy_cfg = get_playwright_proxy()
    print(f"Using proxy: {bool(proxy_cfg)}")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            proxy=proxy_cfg,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        context = browser.new_context(
            timezone_id=TIMEZONE,
            locale="en-US",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/133.0.0.0 Safari/537.36"
            ),
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        page = context.new_page()

        def handle_response(response):
            if "/api/data/matches" in response.url:
                m = re.search(r"[?&]date=(\d{8})", response.url)
                d_key = m.group(1) if m else "unknown"
                if response.status == 200:
                    try:
                        results[d_key] = response.json()
                    except Exception as e:
                        print(f"  [{d_key}] JSON parse error: {e}", file=sys.stderr)
                else:
                    print(f"  [{d_key}] /api/data/matches returned HTTP {response.status}", file=sys.stderr)

        page.on("response", handle_response)

        try:
            page.goto(home_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(4000)
        except Exception as e:
            print(f"  Home warmup error: {e}", file=sys.stderr)

        for date_str in dates:
            if date_str in results:
                print(f"  [{date_str}] Captured via XHR")
                continue
            date_url = urlunparse(("https", fotmob_host, "/", "", f"date={date_str}", ""))
            try:
                page.goto(date_url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(4000)

                if date_str in results:
                    print(f"  [{date_str}] Captured via XHR")
                    continue

                ssr = extract_next_data_leagues(page)
                if ssr:
                    results[date_str] = ssr
                    print(f"  [{date_str}] Extracted from __NEXT_DATA__")
                    continue

                print(f"  [{date_str}] No data found (title={page.title()!r})", file=sys.stderr)
            except Exception as e:
                print(f"  [{date_str}] Navigation error: {e}", file=sys.stderr)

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

    date_list = [
        (local_today + timedelta(days=day)).strftime("%Y%m%d")
        for day in range(FUTURE_DAYS + 1)
    ]

    print(f"Fetching {len(date_list)} days: {date_list[0]} -> {date_list[-1]}")
    date_payloads = fetch_all_dates(date_list)

    if not date_payloads:
        print("All requests failed. Keeping old data file intact.", file=sys.stderr)
        sys.exit(1)

    all_matches = []
    seen_ids = set()

    for date_str in date_list:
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
