#!/usr/bin/env python3
import base64
import hashlib
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlunparse
from zoneinfo import ZoneInfo

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"


def build_xmas_header(api_path: str) -> str:
    """Generates FotMob's x-mas header payload for /api/data/matches."""
    body = {
        "url": api_path,
        "code": int(datetime.now(timezone.utc).timestamp() * 1000),
        "foo": "production:bedca790224f63165aac9187afc9d5c71072f78e",
    }
    raw_json = json.dumps(body, separators=(",", ":"))
    # Standard FotMob client signing salt
    secret = "00000000-0000-0000-0000-000000000000"
    sig = hashlib.md5((raw_json + secret).encode("utf-8")).hexdigest().upper()
    token_obj = {"body": body, "signature": sig}
    return base64.b64encode(
        json.dumps(token_obj, separators=(",", ":")).encode("utf-8")
    ).decode("utf-8")


def fetch_fotmob_date(date_str: str) -> dict | None:
    fotmob_host = "www." + "fotmob" + ".com"
    tz_encoded = quote(TIMEZONE, safe="")
    api_path = f"/api/data/matches?date={date_str}&timezone={tz_encoded}&ccode3=NPL"
    url = urlunparse(("https", fotmob_host, "/api/data/matches", "", f"date={date_str}&timezone={tz_encoded}&ccode3=NPL", ""))

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/133.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://{fotmob_host}/",
            "x-mas": build_xmas_header(api_path),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"  [{date_str}] API request error: {e}", file=sys.stderr)
    return None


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

    fallback_ts = datetime.fromtimestamp(
        (m.get("timeTS") or 0) / 1000, tz=timezone.utc
    ).strftime("%Y-%m-%dT%H:%MZ")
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

    print(f"Fetching {len(target_dates)} days from FotMob: {target_dates[0]} -> {target_dates[-1]}")
    date_payloads = {}
    for d in target_dates:
        payload = fetch_fotmob_date(d)
        if payload and payload.get("leagues"):
            date_payloads[d] = payload
            print(f"  [{d}] Fetched successfully")

    if not date_payloads:
        print("All FotMob requests failed. Keeping old data file intact.", file=sys.stderr)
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

                    fallback_ts = datetime.fromtimestamp(
                        (m.get("timeTS") or 0) / 1000, tz=timezone.utc
                    ).strftime("%Y-%m-%dT%H:%MZ")
                    utc_time = status.get("utcTime") or fallback_ts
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

    all_matches.sort(key=lambda m: m.get("start") or "")
    OUT_FILE.write_text(
        json.dumps({"matches": all_matches}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {len(all_matches)} matches -> {OUT_FILE}")


if __name__ == "__main__":
    main()
