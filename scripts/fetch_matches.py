#!/usr/bin/env python3
import base64
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlunparse
from zoneinfo import ZoneInfo

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"

ZENROWS_API_KEY = os.environ.get("ZENROWS_API_KEY", "").strip()


def find_leagues_payload(obj) -> dict | None:
    """Recursively finds any dict containing 'leagues' with a 'matches' list."""
    if isinstance(obj, dict):
        leagues = obj.get("leagues")
        if isinstance(leagues, list) and len(leagues) > 0:
            if any(isinstance(lg, dict) and isinstance(lg.get("matches"), list) for lg in leagues):
                return obj
        for v in obj.values():
            found = find_leagues_payload(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = find_leagues_payload(item)
            if found:
                return found
    return None


def decode_xhr_item(item: dict) -> dict | None:
    """Extracts and parses JSON from any field name ZenRows uses in xhr items."""
    for key in ("body", "response", "data", "text", "content"):
        val = item.get(key)
        if not val:
            continue
        if isinstance(val, dict):
            return val
        if isinstance(val, str):
            s = val.strip()
            if s.startswith("{"):
                try:
                    return json.loads(s)
                except Exception:
                    pass
            try:
                decoded = base64.b64decode(s).decode("utf-8", errors="ignore").strip()
                if decoded.startswith("{"):
                    return json.loads(decoded)
            except Exception:
                pass
    return None


def fetch_all_dates(date_list: list[str]) -> dict[str, dict]:
    """Loads FotMob page via ZenRows js_render + json_response and extracts /api/data/matches."""
    if not ZENROWS_API_KEY:
        print("Error: ZENROWS_API_KEY environment variable is not set.", file=sys.stderr)
        return {}

    results: dict[str, dict] = {}
    fotmob_host = "www." + "fotmob" + ".com"
    zenrows_host = "api." + "zenrows" + ".com"

    for idx, date_str in enumerate(date_list):
        page_url = urlunparse(("https", fotmob_host, "/", "", f"date={date_str}", ""))
        zenrows_params = urlencode({
            "apikey": ZENROWS_API_KEY,
            "url": page_url,
            "js_render": "true",
            "premium_proxy": "true",
            "json_response": "true",
            "wait": "5000",
        })
        api_url = urlunparse(("https", zenrows_host, "/v1/", "", zenrows_params, ""))

        req = urllib.request.Request(api_url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                bundle = json.loads(resp.read().decode("utf-8"))
                xhr_list = bundle.get("xhr") or []
                matched = None

                for item in xhr_list:
                    if "/api/data/matches" in (item.get("url") or ""):
                        parsed_body = decode_xhr_item(item)
                        found = find_leagues_payload(parsed_body)
                        if found:
                            matched = found
                            break
                        elif idx == 0:
                            print(
                                f"  [DEBUG MATCH XHR] keys={list(item.keys())} raw_sample={str(item)[:300]}",
                                file=sys.stderr,
                            )

                if not matched:
                    for item in xhr_list:
                        parsed_body = decode_xhr_item(item)
                        found = find_leagues_payload(parsed_body)
                        if found:
                            matched = found
                            break

                if matched:
                    results[date_str] = matched
                    print(f"  [{date_str}] Extracted {len(matched.get('leagues', []))} leagues via ZenRows")
                else:
                    print(
                        f"  [{date_str}] Page loaded (xhr count={len(xhr_list)}), no matches payload found",
                        file=sys.stderr,
                    )
        except Exception as e:
            print(f"  [{date_str}] ZenRows request failed: {e}", file=sys.stderr)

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

    date_list = [
        (local_today + timedelta(days=day)).strftime("%Y%m%d")
        for day in range(FUTURE_DAYS + 1)
    ]

    print(f"Fetching {len(date_list)} days from FotMob via ZenRows: {date_list[0]} -> {date_list[-1]}")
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
    print(f"\nWrote {len(all_matches)} matches -> {OUT_FILE}")


if __name__ == "__main__":
    main()
