#!/usr/bin/env python3
"""
ESPN soccer scraper — matches only, no scorecards.

Pulls every soccer league ESPN publishes, for every date in the window,
and writes the same {"matches": [...]} schema to data/all-matches.json.

Stdlib only — no pip install, no Playwright, no stealth.
"""
import json
import re
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"

LEAGUES_URL = "https://sports.core.api.espn.com/v2/sports/soccer/leagues?limit=1000"
SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={date}"

UA = "Mozilla/5.0 (compatible; football-worker/1.0)"
REQUEST_TIMEOUT = 20
RETRIES = 2

FALLBACK_SLUGS = [
    "eng.1", "eng.2", "eng.3", "eng.4", "eng.5",
    "esp.1", "esp.2", "ita.1", "ita.2", "ger.1", "ger.2",
    "fra.1", "fra.2", "ned.1", "por.1", "sco.1",
    "uefa.champions", "uefa.europa", "uefa.europa.conf",
    "concacaf.champions", "concacaf.leagues.cup",
    "usa.1", "usa.nwsl", "mex.1", "bra.1", "arg.1",
    "ksa.1", "jpn.1", "kor.1", "aus.1", "ind.1",
]


def http_get_json(url: str):
    last_err = None
    for attempt in range(RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}"
        except Exception as e:
            last_err = str(e)
        if attempt < RETRIES:
            time.sleep(0.6 * (attempt + 1))
    print(f"  [warn] {url} -> {last_err}", file=sys.stderr)
    return None


def fetch_league_slugs() -> list[str]:
    data = http_get_json(LEAGUES_URL)
    slugs = []
    if isinstance(data, dict):
        items = data.get("items") or data.get("leagues") or []
        for it in items:
            if isinstance(it, dict):
                slug = it.get("slug") or it.get("abbreviation")
                if slug:
                    slugs.append(str(slug))
    elif isinstance(data, list):
        for it in data:
            if isinstance(it, dict) and it.get("slug"):
                slugs.append(str(it["slug"]))
    seen = set()
    out = []
    for s in slugs:
        if s not in seen:
            seen.add(s)
            out.append(s)
    if not out:
        print("  [warn] league list empty — using fallback slugs", file=sys.stderr)
        return list(FALLBACK_SLUGS)
    return out


def normalize_start(iso: str) -> str:
    if not iso:
        return ""
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})", iso)
    return (m.group(1) + "Z") if m else iso


def team_slug(name: str) -> str:
    if not name:
        return "unknown"
    return re.sub(r"[^a-z0-9]", "", name.strip().lower())


def parse_event(ev: dict, league_name: str, league_country: str) -> dict | None:
    try:
        comps = (ev.get("competitions") or [{}])[0]
        competitors = comps.get("competitors") or []
        home = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not home or not away:
            return None
        h_team = home.get("team") or {}
        a_team = away.get("team") or {}

        def logo(t):
            logos = t.get("logos") or []
            if logos and isinstance(logos[0], dict):
                return logos[0].get("href") or ""
            return t.get("logo") or ""

        status = (ev.get("status") or {}).get("type") or {}
        if status.get("completed") or status.get("name") == "STATUS_CANCELED":
            return None

        start = normalize_start(ev.get("date") or "")
        if not start:
            return None

        return {
            "team1": h_team.get("displayName") or h_team.get("name") or "TBD",
            "team2": a_team.get("displayName") or a_team.get("name") or "TBD",
            "team1_logo": logo(h_team),
            "team1_logo_fallback": logo(h_team),
            "team2_logo": logo(a_team),
            "team2_logo_fallback": logo(a_team),
            "league": league_name or "Football",
            "league_id": None,
            "league_country": league_country or "",
            "start": start,
            "duration": 2.2,
            "event_id": ev.get("id"),
            "slug": team_slug(h_team.get("displayName") or h_team.get("name") or ""),
        }
    except Exception as e:
        print(f"  [warn] skip event: {e}", file=sys.stderr)
        return None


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
    slugs = fetch_league_slugs()
    print(f"ESPN soccer leagues: {len(slugs)}")

    all_matches = []
    seen_ids = set()
    ok_requests = 0
    total_requests = 0

    for date_str in target_dates:
        for slug in slugs:
            total_requests += 1
            url = SCOREBOARD_URL.format(slug=slug, date=date_str)
            data = http_get_json(url)
            if not isinstance(data, dict):
                continue
            ok_requests += 1
            events = data.get("events") or []
            for ev in events:
                try:
                    league_obj = (data.get("leagues") or [{}])[0] if data.get("leagues") else {}
                    league_name = league_obj.get("name") or ""
                    league_country = ""
                    if isinstance(league_obj.get("country"), dict):
                        league_country = league_obj["country"].get("abbreviation") or ""
                    tm = parse_event(ev, league_name, league_country)
                    if not tm:
                        continue
                    start_dt = datetime.strptime(tm["start"][:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
                    if start_dt < cutoff_start or start_dt > cutoff_end:
                        continue
                    eid = tm["event_id"]
                    if eid is not None:
                        if eid in seen_ids:
                            continue
                        seen_ids.add(eid)
                    all_matches.append(tm)
                except Exception as e:
                    print(f"  [warn] {slug} {date_str} item: {e}", file=sys.stderr)

    print(f"Requests OK: {ok_requests}/{total_requests}")
    if ok_requests == 0:
        print("All ESPN requests failed. Keeping old data file intact.", file=sys.stderr)
        sys.exit(0)

    all_matches.sort(key=lambda m: m.get("start") or "")
    OUT_FILE.write_text(json.dumps({"matches": all_matches}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nWrote {len(all_matches)} matches -> {OUT_FILE}")


if __name__ == "__main__":
    main()
