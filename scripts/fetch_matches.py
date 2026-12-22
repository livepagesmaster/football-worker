
#!/usr/bin/env python3

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180
MAX_RETRIES = 3

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"


def fetch_all_dates(dates: list[str]) -> dict[str, dict]:

    results = {}

    host = "www.fotmob.com"
    home_url = f"https://{host}/"

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )

        context = browser.new_context(
            timezone_id=TIMEZONE,
            locale="en-US",
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )

        page = context.new_page()

        page.set_default_timeout(30000)

        # Block unnecessary resources.
        page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in {
                "image",
                "media",
                "font",
            }
            else route.continue_(),
        )

        # Capture FotMob API responses.
        def handle_response(response):

            if "/api/data/matches" not in response.url:
                return

            try:

                query = parse_qs(
                    urlparse(response.url).query
                )

                date_str = query.get("date", [None])[0]

                if not date_str:
                    return

                if response.status != 200:
                    print(
                        f"  [{date_str}] HTTP {response.status}",
                        file=sys.stderr,
                    )
                    return

                data = response.json()

                if not isinstance(data, dict):
                    print(
                        f"  [{date_str}] Unexpected response format",
                        file=sys.stderr,
                    )
                    return

                if "leagues" not in data:
                    print(
                        f"  [{date_str}] Missing leagues in response",
                        file=sys.stderr,
                    )
                    return

                results[date_str] = data

                print(
                    f"  [{date_str}] Captured successfully"
                )

            except Exception as e:

                print(
                    f"  API response error: {e}",
                    file=sys.stderr,
                )

        page.on("response", handle_response)

        # Establish FotMob session.
        try:

            print("Opening FotMob...")

            response = page.goto(
                home_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            if response:
                print(
                    f"FotMob homepage HTTP: {response.status}"
                )

            page.wait_for_timeout(4000)

        except Exception as e:

            print(
                f"Homepage loading warning: {e}",
                file=sys.stderr,
            )

        # Fetch every requested date.
        for date_str in dates:

            if date_str in results:
                continue

            for attempt in range(1, MAX_RETRIES + 1):

                if date_str in results:
                    break

                print(
                    f"Fetching {date_str} "
                    f"(attempt {attempt}/{MAX_RETRIES})"
                )

                query = urlencode({
                    "date": date_str,
                    "timezone": TIMEZONE,
                })

                date_url = (
                    f"https://{host}/?{query}"
                )

                try:

                    page.goto(
                        date_url,
                        wait_until="domcontentloaded",
                        timeout=45000,
                    )

                    # Allow the API response to arrive.
                    page.wait_for_timeout(3500)

                    if date_str in results:
                        break

                    print(
                        f"  No API response captured for {date_str}",
                        file=sys.stderr,
                    )

                except Exception as e:

                    print(
                        f"  Attempt failed: {e}",
                        file=sys.stderr,
                    )

                if date_str not in results:
                    page.wait_for_timeout(2000 * attempt)

        browser.close()

    return results


def team_slug(name: str) -> str:

    if not name:
        return "unknown"

    return re.sub(
        r"[^a-z0-9]",
        "",
        name.strip().lower(),
    )


def logo_url(team_id):

    if not team_id:
        return ""

    host = "img.singhs.com.np"

    return urlunparse((
        "https",
        host,
        f"/team/{team_id}.png",
        "",
        "",
        "",
    ))


def logo_fallback(team_id):

    if not team_id:
        return ""

    host = "images.fotmob.com"

    return urlunparse((
        "https",
        host,
        f"/image_resources/logo/teamlogo/{team_id}.png",
        "",
        "",
        "",
    ))


def normalize_start(utc_time):

    if not utc_time:
        return None

    m = re.match(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})",
        utc_time,
    )

    if m:
        return m.group(1) + "Z"

    return utc_time


def transform_match(lg: dict, m: dict) -> dict:

    team1 = (m.get("home") or {}).get("name") or "TBD"
    team2 = (m.get("away") or {}).get("name") or "TBD"

    home_id = (m.get("home") or {}).get("id")
    away_id = (m.get("away") or {}).get("id")

    league = lg.get("name") or "Football"

    league_id = (
        lg.get("primaryId")
        or lg.get("id")
    )

    league_country = lg.get("ccode") or ""

    fallback_ts = datetime.fromtimestamp(
        (m.get("timeTS") or 0) / 1000,
        tz=timezone.utc,
    ).strftime("%Y-%m-%dT%H:%MZ")

    start = normalize_start(
        (m.get("status") or {}).get("utcTime")
        or fallback_ts
    )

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

    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    now = datetime.now(timezone.utc)

    local_today = now.astimezone(
        ZoneInfo(TIMEZONE)
    ).date()

    cutoff_start = now - timedelta(
        minutes=LIVE_GRACE_MINUTES
    )

    cutoff_end = now + timedelta(
        days=FUTURE_DAYS
    )

    target_dates = [
        (
            local_today + timedelta(days=day)
        ).strftime("%Y%m%d")
        for day in range(FUTURE_DAYS + 1)
    ]

    print("\n================================")
    print("       FOOTBALL MATCH SCRAPER")
    print("================================")

    print(
        f"Fetching {len(target_dates)} dates:"
    )

    print(
        f"{target_dates[0]} -> {target_dates[-1]}"
    )

    date_payloads = fetch_all_dates(
        target_dates
    )

    # Never overwrite good data with incomplete results.
    missing_dates = [
        d for d in target_dates
        if d not in date_payloads
    ]

    if missing_dates:

        print(
            "\nERROR: Some dates failed:",
            missing_dates,
            file=sys.stderr,
        )

        print(
            "Keeping previous match data intact.",
            file=sys.stderr,
        )

        sys.exit(1)

    all_matches = []
    seen_ids = set()

    for date_str in target_dates:

        data = date_payloads[date_str]

        for lg in data.get("leagues") or []:

            for m in lg.get("matches") or []:

                try:

                    status = m.get("status") or {}

                    if (
                        status.get("finished")
                        or status.get("cancelled")
                    ):
                        continue

                    fallback_ts = datetime.fromtimestamp(
                        (m.get("timeTS") or 0) / 1000,
                        tz=timezone.utc,
                    ).strftime("%Y-%m-%dT%H:%MZ")

                    utc_time = (
                        status.get("utcTime")
                        or fallback_ts
                    )

                    start_dt = datetime.strptime(
                        utc_time[:16],
                        "%Y-%m-%dT%H:%M",
                    ).replace(tzinfo=timezone.utc)

                    if (
                        start_dt < cutoff_start
                        or start_dt > cutoff_end
                    ):
                        continue

                    tm = transform_match(lg, m)

                    eid = tm["event_id"]

                    if eid is not None:

                        if eid in seen_ids:
                            continue

                        seen_ids.add(eid)

                    all_matches.append(tm)

                except Exception as e:

                    print(
                        f"Warning: skipping match: {e}",
                        file=sys.stderr,
                    )

    all_matches.sort(
        key=lambda m: m.get("start") or ""
    )

    output = {
        "matches": all_matches
    }

    temp_file = OUT_FILE.with_suffix(".tmp")

    temp_file.write_text(
        json.dumps(
            output,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    temp_file.replace(OUT_FILE)

    print("\n================================")
    print("           SUCCESS")
    print("================================")

    print(
        f"Total matches: {len(all_matches)}"
    )

    print(
        f"Output: {OUT_FILE}"
    )


if __name__ == "__main__":
    main()
