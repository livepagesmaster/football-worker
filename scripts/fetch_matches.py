#!/usr/bin/env python3
import asyncio
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import nodriver as uc

SOURCE_URL = "https://www.fotmob.com/api/data/matches"
TIMEZONE = "Asia%2FKathmandu"
REGION = "NPL"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"


async def fetch_date_with_browser(date_str: str) -> dict:
    """Drive real Chrome, warm up via homepage to resolve Turnstile, then fetch API JSON."""
    api_url = (
        f"{SOURCE_URL}?date={date_str}"
        f"&timezone={TIMEZONE}&ccode3={REGION}&includeNextDayLateNight=true"
    )

    config = uc.Config(
        browser_executable_path="/usr/bin/google-chrome",
        browser_args=[
            "--headless=new",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
        ],
    )
    browser = await uc.start(config=config)

    try:
        # Step 1: warm up — visit homepage and let Turnstile resolve
        print(f"  [{date_str}] Warming up browser on fotmob.com...", file=sys.stderr)
        await browser.get("https://www.fotmob.com/")
        await asyncio.sleep(6)  # give Turnstile time to auto-resolve

        # Step 2: navigate to the API URL
        page = await browser.get(api_url)
        await asyncio.sleep(3)  # wait for JSON to render into <pre>

        content = await page.get_content()

        # Step 3: extract JSON from <pre> wrapper
        match = re.search(r"<pre[^>]*>(.*?)</pre>", content, re.DOTALL)
        if match:
            raw = match.group(1)
            # unescape HTML entities if present
            raw = raw.replace("&quot;", '"').replace("&amp;", "&")
            return json.loads(raw)

        # fallback: if content is raw JSON
        stripped = content.strip()
        if stripped.startswith("{"):
            return json.loads(stripped)

        raise Exception(f"Could not extract JSON for {date_str}. Content preview: {content[:300]}")

    finally:
        browser.stop()


def team_slug(name: str) -> str:
    if not name:
        return "unknown"
    return re.sub(r"[^a-z0-9]", "", name.strip().lower())


def logo_url(team_id):
    if not team_id:
        return ""
    return f"https://img.singhs.com.np/team/{team_id}.png"


def logo_fallback(team_id):
    if not team_id:
        return ""
    return f"https://images.fotmob.com/image_resources/logo/teamlogo/{team_id}.png"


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

    start = normalize_start(
        (m.get("status") or {}).get("utcTime")
        or datetime.fromtimestamp(
            (m.get("timeTS") or 0) / 1000, tz=timezone.utc
        ).strftime("%Y-%m-%dT%H:%MZ")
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


async def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    cutoff_start = now - timedelta(minutes=LIVE_GRACE_MINUTES)
    cutoff_end = now + timedelta(days=FUTURE_DAYS)

    all_matches = []
    seen_ids = set()
    success_count = 0
    failed_dates = []

    for day in range(FUTURE_DAYS + 1):
        d = now + timedelta(days=day)
        date_str = d.strftime("%Y%m%d")
        try:
            data = await fetch_date_with_browser(date_str)
            success_count += 1

            for lg in (data.get("leagues") or []):
                for m in (lg.get("matches") or []):
                    try:
                        status = m.get("status") or {}
                        if status.get("finished") or status.get("cancelled"):
                            continue

                        utc_time = status.get("utcTime") or datetime.fromtimestamp(
                            (m.get("timeTS") or 0) / 1000, tz=timezone.utc
                        ).strftime("%Y-%m-%dT%H:%MZ")
                        start_dt = datetime.strptime(
                            utc_time[:16], "%Y-%m-%dT%H:%M"
                        ).replace(tzinfo=timezone.utc)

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

        except Exception as e:
            failed_dates.append(date_str)
            print(f"  [{date_str}] FAILED: {e}", file=sys.stderr)
            continue

    print(f"\nSummary: {success_count}/{FUTURE_DAYS + 1} days OK", file=sys.stderr)
    if failed_dates:
        print(f"Failed dates: {', '.join(failed_dates)}", file=sys.stderr)

    if success_count == 0:
        print("ERROR: All requests failed. Data file NOT updated.", file=sys.stderr)
        sys.exit(1)

    if not all_matches:
        print("WARNING: 0 matches after filtering. Keeping old file.", file=sys.stderr)
        sys.exit(0)

    all_matches.sort(key=lambda m: m.get("start") or "")
    OUT_FILE.write_text(
        json.dumps({"matches": all_matches}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {len(all_matches)} matches -> {OUT_FILE}")


if __name__ == "__main__":
    # nodriver officially requires uc.loop(), do not use asyncio.run()
    uc.loop().run_until_complete(main())
