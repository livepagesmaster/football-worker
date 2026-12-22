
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


def fetch_all_dates(dates: list[str]) -> dict[str, dict]:
    """
    Loads FotMob using headless Chromium and captures
    /api/data/matches responses.

    Logs HTTP statuses and failed requests for diagnosis.
    """

    results: dict[str, dict] = {}

    fotmob_host = "www.fotmob.com"
    home_url = f"https://{fotmob_host}/"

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
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )

        page = context.new_page()

        # Block unnecessary resources to reduce execution time.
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

        def handle_response(response):

            if "/api/data/matches" not in response.url:
                return

            print(
                f"  [API RESPONSE] HTTP {response.status}: "
                f"{response.url}",
                flush=True,
            )

            match = re.search(
                r"[?&]date=(\d{8})",
                response.url,
            )

            if not match:
                return

            date_str = match.group(1)

            if response.status == 200:

                try:
                    payload = response.json()

                    if isinstance(payload, dict):
                        results[date_str] = payload

                        print(
                            f"  [{date_str}] JSON captured successfully",
                            flush=True,
                        )

                except Exception as e:

                    print(
                        f"  [{date_str}] JSON parsing error: {e}",
                        file=sys.stderr,
                        flush=True,
                    )

        def handle_failed_request(request):

            if "/api/data/matches" in request.url:

                print(
                    f"  [API REQUEST FAILED] {request.url} "
                    f"| {request.failure}",
                    file=sys.stderr,
                    flush=True,
                )

        page.on("response", handle_response)
        page.on("requestfailed", handle_failed_request)

        try:

            print(
                "Opening FotMob homepage...",
                flush=True,
            )

            response = page.goto(
                home_url,
                wait_until="domcontentloaded",
                timeout=45000,
            )

            print(
                "Homepage HTTP status: "
                f"{response.status if response else 'No response'}",
                flush=True,
            )

            page.wait_for_timeout(5000)

            for date_str in dates:

                if date_str in results:
                    print(
                        f"  [{date_str}] Already captured",
                        flush=True,
                    )
                    continue

                date_url = (
                    f"https://{fotmob_host}/"
                    f"?date={date_str}&timezone={TIMEZONE}"
                )

                print(
                    f"\nRequesting date: {date_str}",
                    flush=True,
                )

                try:

                    response = page.goto(
                        date_url,
                        wait_until="domcontentloaded",
                        timeout=45000,
                    )

                    print(
                        "  Page navigation status: "
                        f"{response.status if response else 'No response'}",
                        flush=True,
                    )

                    # Allow client-side JavaScript requests to complete.
                    page.wait_for_timeout(5000)

                    if date_str in results:

                        print(
                            f"  [{date_str}] Successfully fetched",
                            flush=True,
                        )

                    else:

                        print(
                            f"  [{date_str}] No successful API response captured",
                            file=sys.stderr,
                            flush=True,
                        )

                except Exception as e:

                    print(
                        f"  [{date_str}] Navigation error: {e}",
                        file=sys.stderr,
                        flush=True,
                    )

        except Exception as e:

            print(
                f"Homepage/browser error: {e}",
                file=sys.stderr,
                flush=True,
            )

        finally:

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

    return urlunparse(
        (
            "https",
            host,
            f"/team/{team_id}.png",
            "",
            "",
            "",
        )
    )


def logo_fallback(team_id):

    if not team_id:
        return ""

    host = "images.fotmob.com"

    return urlunparse(
        (
            "https",
            host,
            f"/image_resources/logo/teamlogo/{team_id}.png",
            "",
            "",
            "",
        )
    )


def normalize_start(utc_time):

    if not utc_time:
        return None

    match = re.match(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})",
        utc_time,
    )

    if match:
        return match.group(1) + "Z"

    return utc_time


def transform_match(lg: dict, m: dict) -> dict:

    team1 = (m.get("home") or {}).get("name") or "TBD"
    team2 = (m.get("away") or {}).get("name") or "TBD"

    home_id = (m.get("home") or {}).get("id")
    away_id = (m.get("away") or {}).get("id")

    league = lg.get("name") or "Football"
    league_id = lg.get("primaryId") or lg.get("id")
    league_country = lg.get("ccode") or ""

    fallback_ts = datetime.fromtimestamp(
        (m.get("timeTS") or 0) / 1000,
        tz=timezone.utc,
    ).strftime("%Y-%m-%dT%H:%MZ")

    start = normalize_start(
        (m.get("status") or {}).get("utcTime") or fallback_ts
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

    print(
        f"Fetching {len(target_dates)} days: "
        f"{target_dates[0]} -> {target_dates[-1]}",
        flush=True,
    )

    date_payloads = fetch_all_dates(target_dates)

    if not date_payloads:

        print(
            "\nAll requests failed. "
            "Keeping old data file intact.",
            file=sys.stderr,
            flush=True,
        )

        sys.exit(0)

    # Do not replace existing data with a partial result.
    if len(date_payloads) != len(target_dates):

        missing_dates = [
            d for d in target_dates
            if d not in date_payloads
        ]

        print(
            "\nWARNING: Some dates were not fetched.",
            file=sys.stderr,
            flush=True,
        )

        print(
            f"Missing dates: {missing_dates}",
            file=sys.stderr,
            flush=True,
        )

        print(
            "Keeping old all-matches.json intact "
            "to avoid publishing incomplete data.",
            file=sys.stderr,
            flush=True,
        )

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

                    if status.get("finished"):
                        continue

                    if status.get("cancelled"):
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
                    ).replace(
                        tzinfo=timezone.utc
                    )

                    if start_dt < cutoff_start:
                        continue

                    if start_dt > cutoff_end:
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
                        f"  Warning: skipping item — {e}",
                        file=sys.stderr,
                        flush=True,
                    )

    all_matches.sort(
        key=lambda m: m.get("start") or ""
    )

    OUT_FILE.write_text(
        json.dumps(
            {"matches": all_matches},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(
        f"\nWrote {len(all_matches)} matches -> {OUT_FILE}",
        flush=True,
    )


if __name__ == "__main__":
    main()
