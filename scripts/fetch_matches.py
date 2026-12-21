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


def parse_kickoff_time(text: str) -> tuple[int, int] | None:
    """Parses both '20:15' and '8:15 PM' formats into (hour_24, minute)."""
    t = text.strip().upper()
    m12 = re.match(r"^(\d{1,2}):(\d{2})\s*(AM|PM)$", t)
    if m12:
        hh, mm, mer = int(m12.group(1)), int(m12.group(2)), m12.group(3)
        if mer == "PM" and hh != 12:
            hh += 12
        elif mer == "AM" and hh == 12:
            hh = 0
        return hh, mm
    m24 = re.match(r"^(\d{1,2}):(\d{2})$", t)
    if m24:
        return int(m24.group(1)), int(m24.group(2))
    return None


def scrape_dom_for_date(page, date_str: str) -> list[dict]:
    """Extracts match cards, team IDs, times, and league headers directly from FotMob's rendered DOM."""
    raw_items = page.evaluate(
        """() => {
            const results = [];
            const links = document.querySelectorAll('a[href*="/matches/"]');
            for (const a of links) {
                const href = a.getAttribute('href') || '';
                const idMatch = href.match(/(\\d+)(?:[#?].*)?$/);
                if (!idMatch) continue;

                let leagueName = 'Football';
                let leagueId = null;
                let parent = a.parentElement;
                for (let i = 0; i < 6 && parent; i++) {
                    const lgLink = parent.querySelector('a[href*="/leagues/"]');
                    if (lgLink) {
                        const txt = (lgLink.innerText || '').trim().split('\\n')[0];
                        if (txt) leagueName = txt;
                        const lm = (lgLink.getAttribute('href') || '').match(/\\/leagues\\/(\\d+)/);
                        if (lm) leagueId = parseInt(lm[1], 10);
                        break;
                    }
                    parent = parent.parentElement;
                }

                const imgs = Array.from(a.querySelectorAll('img'));
                const teamIds = [];
                for (const img of imgs) {
                    const src = img.getAttribute('src') || img.getAttribute('data-src') || '';
                    const tm = src.match(/teamlogo\\/(\\d+)/);
                    if (tm) teamIds.push(parseInt(tm[1], 10));
                }

                const lines = (a.innerText || '')
                    .split('\\n')
                    .map(s => s.trim())
                    .filter(Boolean);

                results.push({
                    id: parseInt(idMatch[1], 10),
                    league: leagueName,
                    league_id: leagueId,
                    teamIds,
                    lines
                });
            }
            return results;
        }"""
    )

    base_dt = datetime.strptime(date_str, "%Y%m%d").replace(tzinfo=ZoneInfo(TIMEZONE))
    now_utc = datetime.now(timezone.utc)
    parsed = []

    for item in raw_items:
        lines = item.get("lines") or []
        if not lines:
            continue

        if any(x in {"FT", "AET", "Pen.", "Canc.", "Postp.", "Abd."} for x in lines):
            continue

        parsed_hm = None
        is_live = False
        for x in lines:
            hm = parse_kickoff_time(x)
            if hm:
                parsed_hm = hm
                break
            if re.match(r"^(\d{1,3}'|HT|LIVE)$", x, re.I):
                is_live = True

        if not parsed_hm and not is_live:
            continue

        teams = [
            x for x in lines
            if not parse_kickoff_time(x)
            and not re.match(r"^(\d{1,3}'|HT|LIVE|\d+|-)$", x, re.I)
        ]
        if len(teams) < 2:
            continue

        if parsed_hm:
            hh, mm = parsed_hm
            local_dt = base_dt.replace(hour=hh, minute=mm)
            utc_iso = local_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        else:
            utc_iso = (now_utc - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%MZ")

        t_ids = item.get("teamIds") or []
        home_id = t_ids[0] if len(t_ids) > 0 else None
        away_id = t_ids[1] if len(t_ids) > 1 else None

        parsed.append({
            "id": item["id"],
            "home": {"name": teams[0], "id": home_id},
            "away": {"name": teams[1], "id": away_id},
            "league": item["league"],
            "league_id": item["league_id"],
            "status": {"utcTime": utc_iso, "finished": False, "cancelled": False},
        })

    return parsed


def fetch_all_dates(dates: list[str]) -> dict[str, list[dict]]:
    results: dict[str, list[dict]] = {}
    fotmob_host = "www." + "fotmob" + ".com"

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = browser.new_context(
            timezone_id=TIMEZONE,
            locale="en-GB",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/133.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()

        for date_str in dates:
            date_url = urlunparse(("https", fotmob_host, "/", "", f"date={date_str}", ""))
            try:
                page.goto(date_url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(3500)
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1000)

                matches = scrape_dom_for_date(page, date_str)
                if matches:
                    results[date_str] = matches
                    print(f"  [{date_str}] Scraped {len(matches)} matches from DOM")
                else:
                    print(f"  [{date_str}] 0 upcoming matches on page", file=sys.stderr)
            except Exception as e:
                print(f"  [{date_str}] Page error: {e}", file=sys.stderr)

        browser.close()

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


def transform_match(m: dict) -> dict:
    team1 = (m.get("home") or {}).get("name") or "TBD"
    team2 = (m.get("away") or {}).get("name") or "TBD"
    home_id = (m.get("home") or {}).get("id")
    away_id = (m.get("away") or {}).get("id")
    start = (m.get("status") or {}).get("utcTime")
    event_id = m.get("id")

    return {
        "team1": team1,
        "team2": team2,
        "team1_logo": logo_url(home_id),
        "team1_logo_fallback": logo_fallback(home_id),
        "team2_logo": logo_url(away_id),
        "team2_logo_fallback": logo_fallback(away_id),
        "league": m.get("league") or "Football",
        "league_id": m.get("league_id"),
        "league_country": "",
        "start": start,
        "duration": 2.2,
        "event_id": event_id,
        "slug": team_slug(team1),
    }


def run_all():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    local_today = now.astimezone(ZoneInfo(TIMEZONE)).date()
    cutoff_start = now - timedelta(minutes=LIVE_GRACE_MINUTES)
    cutoff_end = now + timedelta(days=FUTURE_DAYS)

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
        for m in (date_payloads.get(date_str) or []):
            try:
                tm = transform_match(m)
                utc_time = tm.get("start")
                if not utc_time:
                    continue
                start_dt = datetime.strptime(utc_time[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
                if start_dt < cutoff_start or start_dt > cutoff_end:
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


run_all()
