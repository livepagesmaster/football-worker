#!/usr/bin/env python3
import base64
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlunparse
from zoneinfo import ZoneInfo
from curl_cffi import requests

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 14
LIVE_GRACE_MINUTES = 180

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUT_FILE = DATA_DIR / "all-matches.json"

FOTMOB_HOST = "www." + "fotmob" + ".com"
PROXY_URL = os.environ.get("PROXY_URL", "").strip()

ESPN_LEAGUES = [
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


def custom_logo_url(team_id) -> str:
    if not team_id:
        return ""
    host = "img." + "singhs.com" + ".np"
    return urlunparse(("https", host, f"/team/{team_id}.png", "", "", ""))


def fotmob_logo_fallback(team_id) -> str:
    if not team_id:
        return ""
    host = "images." + "fotmob" + ".com"
    return urlunparse(
        ("https", host, f"/image_resources/logo/teamlogo/{team_id}.png", "", "", "")
    )


def normalize_start(utc_time: str | None) -> str | None:
    if not utc_time:
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})", utc_time)
    if m:
        return m.group(1) + "Z"
    return utc_time


def build_xmas_header(api_path: str, build_id: str) -> str:
    body = {
        "url": api_path,
        "code": int(datetime.now(timezone.utc).timestamp() * 1000),
        "foo": build_id,
    }
    raw_json = json.dumps(body, separators=(",", ":"))
    secret = "00000000-0000-0000-0000-000000000000"
    sig = hashlib.md5((raw_json + secret).encode("utf-8")).hexdigest().upper()
    token_obj = {"body": body, "signature": sig}
    return base64.b64encode(
        json.dumps(token_obj, separators=(",", ":")).encode("utf-8")
    ).decode("utf-8")


def fetch_via_fotmob(
    date_list: list[str], cutoff_start: datetime, cutoff_end: datetime
) -> list[dict] | None:
    if not PROXY_URL:
        return None
    proxies = {"http": PROXY_URL, "https": PROXY_URL}
    session = requests.Session(impersonate="chrome", proxies=proxies)
    build_id = "production:bedca790224f63165aac9187afc9d5c71072f78e"
    try:
        home_url = urlunparse(("https", FOTMOB_HOST, "/", "", "", ""))
        resp = session.get(home_url, timeout=20)
        m = re.search(r'"buildId"\s*:\s*"([^"]+)"', resp.text)
        if m:
            build_id = f"production:{m.group(1)}"
    except Exception as e:
        print(f"FotMob proxy warmup failed: {e}", file=sys.stderr)
        return None

    all_matches = []
    seen_ids = set()
    tz_encoded = quote(TIMEZONE, safe="")
    for date_str in date_list:
        query = f"date={date_str}&timezone={tz_encoded}&ccode3=NPL"
        api_path = f"/api/data/matches?{query}"
        url = urlunparse(("https", FOTMOB_HOST, "/api/data/matches", "", query, ""))
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://{FOTMOB_HOST}/",
            "x-mas": build_xmas_header(api_path, build_id),
        }
        try:
            r = session.get(url, headers=headers, timeout=20)
            if r.status_code != 200:
                continue
            data = r.json()
            for lg in (data.get("leagues") or []):
                for m in (lg.get("matches") or []):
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
                    eid = m.get("id")
                    if eid is not None and eid in seen_ids:
                        continue
                    if eid is not None:
                        seen_ids.add(eid)
                    home_id = (m.get("home") or {}).get("id")
                    away_id = (m.get("away") or {}).get("id")
                    team1 = (m.get("home") or {}).get("name") or "TBD"
                    team2 = (m.get("away") or {}).get("name") or "TBD"
                    all_matches.append({
                        "team1": team1,
                        "team2": team2,
                        "team1_logo": custom_logo_url(home_id),
                        "team1_logo_fallback": fotmob_logo_fallback(home_id),
                        "team2_logo": custom_logo_url(away_id),
                        "team2_logo_fallback": fotmob_logo_fallback(away_id),
                        "league": lg.get("name") or "Football",
                        "league_id": lg.get("primaryId") or lg.get("id"),
                        "league_country": lg.get("ccode") or "",
                        "start": normalize_start(utc_time),
                        "duration": 2.2,
                        "event_id": eid,
                        "slug": team_slug(team1),
                    })
        except Exception as e:
            print(f"  [FotMob {date_str}] Error: {e}", file=sys.stderr)
    return all_matches if all_matches else None


def fetch_via_espn(
    local_today, cutoff_start: datetime, cutoff_end: datetime
) -> list[dict]:
    start_str = local_today.strftime("%Y%m%d")
    end_str = (local_today + timedelta(days=FUTURE_DAYS)).strftime("%Y%m%d")
    date_range = f"{start_str}-{end_str}"
    session = requests.Session(impersonate="chrome")
    host = ".".join(["site", "api", "espn", "com"])
    all_matches = []
    seen_ids = set()
    for slug, league_name, league_id, country in ESPN_LEAGUES:
        path = "/".join(["", "apis", "site", "v2", "sports", "soccer", slug, "scoreboard"])
        url = urlunparse(("https", host, path, "", f"dates={date_range}&limit=200", ""))
        try:
            resp = session.get(url, timeout=15)
            if resp.status_code != 200:
                continue
            events = (resp.json()).get("events") or []
            for ev in events:
                comps = ev.get("competitions") or []
                if not comps:
                    continue
                comp = comps[0]
                status_type = ((comp.get("status") or {}).get("type") or {})
                if status_type.get("state") == "post" or status_type.get("completed"):
                    continue
                competitors = comp.get("competitors") or []
                home = next((c for c in competitors if c.get("homeAway") == "home"), None)
                away = next((c for c in competitors if c.get("homeAway") == "away"), None)
                if not home or not away:
                    continue
                start = normalize_start(ev.get("date"))
                if not start:
                    continue
                start_dt = datetime.strptime(
                    start[:16], "%Y-%m-%dT%H:%M"
                ).replace(tzinfo=timezone.utc)
                if start_dt < cutoff_start or start_dt > cutoff_end:
                    continue
                eid = ev.get("id")
                eid_val = int(eid) if str(eid).isdigit() else eid
                if eid_val is not None and eid_val in seen_ids:
                    continue
                if eid_val is not None:
                    seen_ids.add(eid_val)
                home_team = home.get("team") or {}
                away_team = away.get("team") or {}
                team1 = home_team.get("displayName") or home_team.get("name") or "TBD"
                team2 = away_team.get("displayName") or away_team.get("name") or "TBD"
                logo1 = home_team.get("logo") or ""
                logo2 = away_team.get("logo") or ""
                all_matches.append({
                    "team1": team1,
                    "team2": team2,
                    "team1_logo": logo1,
                    "team1_logo_fallback": logo1,
                    "team2_logo": logo2,
                    "team2_logo_fallback": logo2,
                    "league": league_name,
                    "league_id": league_id,
                    "league_country": country,
                    "start": start,
                    "duration": 2.2,
                    "event_id": eid_val,
                    "slug": team_slug(team1),
                })
        except Exception as e:
            print(f"  [ESPN {slug}] Error: {e}", file=sys.stderr)
    return all_matches


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    local_today = now.astimezone(ZoneInfo(TIMEZONE)).date()
    cutoff_start = now - timedelta(minutes=LIVE_GRACE_MINUTES)
    cutoff_end = now + timedelta(days=FUTURE_DAYS)

    date_list = list(
        (local_today + timedelta(days=d)).strftime("%Y%m%d")
        for d in range(FUTURE_DAYS + 1)
    )

matches = fetch_via_fotmob(date_list, cutoff_start, cutoff_end)
source = "FotMob"
if not matches:
print("Fetching directly via ESPN open JSON feed...")
matches = fetch_via_espn(local_today, cutoff_start, cutoff_end)
source = "ESPN"
if not matches:
print("All sources returned 0 matches. Keeping old data file intact.", file=sys.stderr)
sys.exit(1)
matches.sort(key=lambda m: m.get("start") or "")
OUT_FILE.write_text(
json.dumps({"matches": matches}, ensure_ascii=False, indent=2),
encoding="utf-8",
)
print(f"Wrote {len(matches)} matches from {source} -> {OUT_FILE}")
main()
