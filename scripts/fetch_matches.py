#!/usr/bin/env python3
import json, re, sys, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlunparse
from zoneinfo import ZoneInfo

TIMEZONE = "Asia/Kathmandu"
FUTURE_DAYS = 7
OUT_FILE = Path(__file__).resolve().parent.parent / "data" / "all-matches.json"

LEAGUES = [
    ("eng.1", "Premier League", 47, "ENG"),
    ("esp.1", "LaLiga", 87, "ESP"),
    ("ita.1", "Serie A", 55, "ITA"),
    ("ger.1", "Bundesliga", 54, "GER"),
    ("fra.1", "Ligue 1", 53, "FRA"),
    ("uefa.champions", "Champions League", 42, "INT"),
    ("uefa.europa", "Europa League", 73, "INT"),
    ("eng.fa", "FA Cup", 132, "ENG"),
    ("eng.league_cup", "EFL Cup", 133, "ENG"),
    ("esp.copa_del_rey", "Copa del Rey", 138, "ESP"),
    ("ita.coppa_italia", "Coppa Italia", 141, "ITA"),
    ("ksa.1", "Saudi Pro League", 536, "KSA"),
    ("usa.1", "MLS", 130, "USA"),
]

now = datetime.now(timezone.utc)
today = now.astimezone(ZoneInfo(TIMEZONE)).date()
cutoff_start = now - timedelta(minutes=180)
cutoff_end = now + timedelta(days=FUTURE_DAYS)

host = ".".join(["site", "api", "espn", "com"])
matches, seen = [], set()

for offset in range(FUTURE_DAYS + 1):
    d_str = (today + timedelta(days=offset)).strftime("%Y%m%d")
    for slug, league, lid, country in LEAGUES:
        path = "/".join(["", "apis", "site", "v2", "sports", "soccer", slug, "scoreboard"])
        url = urlunparse(("https", host, path, "", f"dates={d_str}", ""))
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for ev in (data.get("events") or []):
                comp = (ev.get("competitions") or [{}])[0]
                st = (comp.get("status") or {}).get("type") or {}
                if st.get("state") == "post" or st.get("completed"):
                    continue
                comps = comp.get("competitors") or []
                h = next((c for c in comps if c.get("homeAway") == "home"), None)
                a = next((c for c in comps if c.get("homeAway") == "away"), None)
                m_dt = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})", ev.get("date") or "")
                if not (h and a and m_dt):
                    continue
                start = m_dt.group(1) + "Z"
                sdt = datetime.strptime(start, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
                if not (cutoff_start <= sdt <= cutoff_end) or ev.get("id") in seen:
                    continue
                seen.add(ev.get("id"))
                ht, at = h.get("team") or {}, a.get("team") or {}
                t1, t2 = ht.get("displayName", "TBD"), at.get("displayName", "TBD")
                matches.append({
                    "team1": t1, "team2": t2,
                    "team1_logo": ht.get("logo", ""), "team1_logo_fallback": ht.get("logo", ""),
                    "team2_logo": at.get("logo", ""), "team2_logo_fallback": at.get("logo", ""),
                    "league": league, "league_id": lid, "league_country": country,
                    "start": start, "duration": 2.2,
                    "event_id": int(ev["id"]) if str(ev.get("id")).isdigit() else ev.get("id"),
                    "slug": re.sub(r"[^a-z0-9]", "", t1.lower()),
                })
        except Exception as e:
            print(f"[{d_str} {slug}] {e}", file=sys.stderr)

if not matches:
    print("0 matches found.", file=sys.stderr)
    sys.exit(1)

matches.sort(key=lambda x: x["start"])
OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
OUT_FILE.write_text(json.dumps({"matches": matches}, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Wrote {len(matches)} matches -> {OUT_FILE}")
