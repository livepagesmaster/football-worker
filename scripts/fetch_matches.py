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

# 'all' gets major leagues; extra slugs catch domestic cups & super cups omitted from 'all'
ESPN_SLUGS = [
    "all",
    "ksa.1",
    "ksa.super_cup",
    "ksa.kings.cup",
    "afc.champions",
    "esp.super_cup",
    "esp.copa_del_rey",
    "ita.super_cup",
    "ita.coppa_italia",
    "eng.fa",
    "eng.league_cup",
    "eng.2",
    "fra.coupe_de_france",
    "ger.dfb_pokal",
    "tur.1",
    "ind.1",
]


def norm_key(name: str) -> str:
    if not name:
        return ""
    s = name.lower().strip()
    s = re.sub(r"\b(fc|afc|cf|sc|ac|as|ssc|rcd|cd|ud|sd|fk|sk|bk|if|ik)\b", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def load_singhs_team_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    host = "img." + "singhs.com" + ".np"
    url = urlunparse(("https", host, "/", "", "", ""))
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/133.0.0.0 Safari/537.36"
            )
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        for m in re.finditer(
            r'["\']?id["\']?\s*:\s*["\']?(\d+)["\']?\s*,\s*["\']?name["\']?\s*:\s*["\']([^"\']+)["\']',
            html,
        ):
            tid, tname = m.group(1), m.group(2)
            k = norm_key(tname)
            if k:
                mapping[k] = tid

        for m in re.finditer(
            r'["\']?name["\']?\s*:\s*["\']([^"\']+)["\']\s*,\s*["\']?id["\']?\s*:\s*["\']?(\d+)["\']?',
            html,
        ):
            tname, tid = m.group(1), m.group(2)
            k = norm_key(tname)
            if k:
                mapping[k] = tid

        for m in re.finditer(
            r'/team/(\d+)\.png[^>]*(?:alt|title|data-name)=["\']([^"\']+)["\']',
            html,
            re.I,
        ):
            tid, tname = m.group(1), m.group(2)
            k = norm_key(tname)
            if k:
                mapping[k] = tid

        print(f"Loaded {len(mapping)} team logos from {host}")
    except Exception as e:
        print(f"Warning: could not load {host} index ({e}), using ESPN logos", file=sys.stderr)

    return mapping


def resolve_team_logos(team_name: str, espn_logo: str, singhs_map: dict[str, str]) -> tuple[str, str]:
    k = norm_key(team_name)
    tid = singhs_map.get(k)
    if tid:
        host = "img." + "singhs.com" + ".np"
        primary = urlunparse(("https", host, f"/team/{tid}.png", "", "", ""))
        return primary, (espn_logo or primary)
    return espn_logo, espn_logo


def fetch_all_dates(dates: list[str]) -> dict[str, list[dict]]:
    """Fetches daily scoreboards across ESPN's global feed plus specific cup/super-cup slugs."""
    results: dict[str, list[dict]] = {}
    espn_host = "site." + "api." + "espn." + "com"

    for date_str in dates:
        day_events: list[dict] = []
        for slug in ESPN_SLUGS:
            path = "/".join(["", "apis", "site", "v2", "sports", "soccer", slug, "scoreboard"])
            limit_q = "limit=500" if slug == "all" else "limit=100"
            date_url = urlunparse(("https", espn_host, path, "", f"dates={date_str}&{limit_q}", ""))
            req = urllib.request.Request(
                date_url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/133.0.0.0 Safari/537.36"
                    ),
                    "Accept": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    if resp.status == 200:
                        payload = json.loads(resp.read().decode("utf-8"))
                        # Attach top-level league metadata if event lacks its own league block
                        top_leagues = payload.get("leagues") or []
                        top_lg = top_leagues[0] if top_leagues else {}
                        for ev in (payload.get("events") or []):
                            if not ev.get("league") and top_lg:
                                ev["league"] = top_lg
                            day_events.append(ev)
            except Exception:
                # Ignore 404/400 on off-season cup slugs
                pass

        if day_events:
            results[date_str] = day_events
            print(f"  [{date_str}] Fetched {len(day_events)} raw events")

    return results


def team_slug(name: str) -> str:
    if not name:
        return "unknown"
    return re.sub(r"[^a-z0-9]", "", name.strip().lower())


def normalize_start(utc_time):
    if not utc_time:
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})", utc_time)
    if m:
        return m.group(1) + "Z"
    return utc_time


def transform_match(ev: dict, singhs_map: dict[str, str]) -> dict | None:
    comps = ev.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]

    competitors = comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), None)
    away = next((c for c in competitors if c.get("homeAway") == "away"), None)
    if not home or not away:
        return None

    home_team = home.get("team") or {}
    away_team = away.get("team") or {}

    team1 = home_team.get("displayName") or home_team.get("name") or "TBD"
    team2 = away_team.get("displayName") or away_team.get("name") or "TBD"

    t1_primary, t1_fallback = resolve_team_logos(team1, home_team.get("logo") or "", singhs_map)
    t2_primary, t2_fallback = resolve_team_logos(team2, away_team.get("logo") or "", singhs_map)

    lg = ev.get("league") or {}
    league = lg.get("name") or lg.get("abbreviation") or "Football"
    raw_lid = lg.get("id")
    league_id = int(raw_lid) if str(raw_lid).isdigit() else raw_lid
    league_country = (lg.get("slug") or "").split(".")[0].upper()

    start = normalize_start(ev.get("date"))
    raw_eid = ev.get("id")
    event_id = int(raw_eid) if str(raw_eid).isdigit() else raw_eid

    return {
        "team1": team1,
        "team2": team2,
        "team1_logo": t1_primary,
        "team1_logo_fallback": t1_fallback,
        "team2_logo": t2_primary,
        "team2_logo_fallback": t2_fallback,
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

    singhs_map = load_singhs_team_map()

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
        for ev in (date_payloads.get(date_str) or []):
            try:
                comps = ev.get("competitions") or []
                if not comps:
                    continue
                status_type = ((comps[0].get("status") or {}).get("type") or {})
                if status_type.get("state") == "post" or status_type.get("completed"):
                    continue

                utc_time = ev.get("date") or ""
                if len(utc_time) < 16:
                    continue
                start_dt = datetime.strptime(utc_time[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)

                if start_dt < cutoff_start or start_dt > cutoff_end:
                    continue

                tm = transform_match(ev, singhs_map)
                if not tm:
                    continue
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
