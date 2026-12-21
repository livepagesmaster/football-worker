#!/usr/bin/env python3
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlunparse
from zoneinfo import ZoneInfo

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"

# Major leagues to fetch (slug -> display name, league_id, country code)
LEAGUES = [
    ("eng.1", "Premier League", 47, "ENG"),
    ("esp.1", "LaLiga", 87, "ESP"),
    ("ita.1", "Serie A", 55, "ITA"),
    ("ger.1", "Bundesliga", 54, "GER"),
    ("fra.1", "Ligue 1", 53, "FRA"),
    ("uefa.champions", "Champions League", 42, "INT"),
    ("uefa.europa", "Europa League", 73, "INT"),
    ("uefa.europa.conf", "Conference League", 10216, "INT"),
    ("eng.fa", "FA Cup", 132, "ENG"),
    ("eng.league_cup", "EFL Cup", 133, "ENG"),
    ("esp.copa_del_rey", "Copa del Rey", 138, "ESP"),
    ("ita.coppa_italia", "Coppa Italia", 141, "ITA"),
    ("ksa.1", "Saudi Pro League", 536, "KSA"),
    ("usa.1", "MLS", 130, "USA"),
    ("fifa.world", "FIFA World Cup", 77, "INT"),
    ("uefa.nations", "UEFA Nations League", 9806, "INT"),
]


def team_slug(name: str) -> str:
    if not name:
        return "unknown"
    return re.sub(r"[^a-z0-9]", "", name.strip().lower())


def custom_logo_url(team_id: str | int | None) -> str:
    if not team_id:
        return ""
    host = "img." + "singhs.com" + ".np"
    return urlunparse(("https", host, f"/team/{team_id}.png", "", "", ""))


def normalize_start(utc_time: str | None) -> str | None:
    if not utc_time:
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})", utc_time)
    if m:
        return m.group(1) + "Z"
    return utc_time


def fetch_league_dates(league_slug: str, date_range: str) -> list[dict]:
    url = (
        f"https://espn.com"
        f"{league_slug}/scoreboard?dates={date_range}&limit=200"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/133.0.0.0 Safari/537.36",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return payload.get("events") or []
    except Exception as e:
        print(f"  [{league_slug}] Warning: {e}", file=sys.stderr)
        return []


def transform_event(
    ev: dict,
    league_name: str,
    league_id: int,
    league_country: str,
) -> dict | None:
    competitions = ev.get("competitions") or []
    if not competitions:
        return None
    comp = competitions[0]

    status_type = ((comp.get("status") or {}).get("type") or {})
    state = status_type.get("state", "")
    # Skip finished or cancelled matches ("post" = finished)
    if state == "post" or status_type.get("completed"):
        return None

    competitors = comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), None)
    away = next((c for c in competitors if c.get("homeAway") == "away"), None)
    if not home or not away:
        return None

    home_team = home.get("team") or {}
    away_team = away.get("team") or {}

    team1 = home_team.get("displayName") or home_team.get("name") or "TBD"
    team2 = away_team.get("displayName") or away_team.get("name") or "TBD"
    home_id = home_team.get("id")
    away_id = away_team.get("id")

    espn_home_logo = home_team.get("logo") or ""
    espn_away_logo = away_team.get("logo") or ""

    start = normalize_start(ev.get("date"))
    event_id = ev.get("id")

    return {
        "team1": team1,
        "team2": team2,
        "team1_logo": espn_home_logo or custom_logo_url(home_id),
        "team1_logo_fallback": custom_logo_url(home_id) or espn_home_logo,
        "team2_logo": espn_away_logo or custom_logo_url(away_id),
        "team2_logo_fallback": custom_logo_url(away_id) or espn_away_logo,
        "league": league_name,
        "league_id": league_id,
        "league_country": league_country,
        "start": start,
        "duration": 2.2,
        "event_id": int(event_id) if str(event_id).isdigit() else event_id,
        "slug": team_slug(team1),
    }


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    local_today = now.astimezone(ZoneInfo(TIMEZONE)).date()
    cutoff_start = now - timedelta(minutes=LIVE_GRACE_MINUTES)
    cutoff_end = now + timedelta(days=FUTURE_DAYS)

    start_str = local_today.strftime("%Y%m%d")
    end_str = (local_today + timedelta(days=FUTURE_DAYS)).strftime("%Y%m%d")
    date_range = f"{start_str}-{end_str}"

    print(f"Fetching matches for {date_range} across {len(LEAGUES)} leagues...")

    all_matches = []
    seen_ids = set()
    successful_leagues = 0

    for slug, league_name, league_id, country in LEAGUES:
        events = fetch_league_dates(slug, date_range)
        if events is not None:
            successful_leagues += 1

        for ev in events:
            try:
                tm = transform_event(ev, league_name, league_id, country)
                if not tm or not tm.get("start"):
                    continue

                start_dt = datetime.strptime(tm["start"][:16], "%Y-%m-%dT%H:%M").replace(
                    tzinfo=timezone.utc
                )
                if start_dt < cutoff_start or start_dt > cutoff_end:
                    continue

                eid = tm["event_id"]
                if eid is not None:
                    if eid in seen_ids:
                        continue
                    seen_ids.add(eid)

                all_matches.append(tm)
            except Exception as e:
                print(f"  Warning: skipping event — {e}", file=sys.stderr)

    if not all_matches and successful_leagues == 0:
        print("All requests failed. Keeping old data file intact.", file=sys.stderr)
        sys.exit(1)

    all_matches.sort(key=lambda m: m.get("start") or "")
    OUT_FILE.write_text(
        json.dumps({"matches": all_matches}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {len(all_matches)} matches -> {OUT_FILE}")


if __name__ == "__main__":
    main()
