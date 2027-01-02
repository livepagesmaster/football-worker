#!/usr/bin/env python3
"""
Builds all three feeds from selected files + links.json.

  selected.json          -> matchfeed.json    (football)
  cricket-selected.json  -> cricket-feed.json (cricket)
  other-selected.json    -> other-feed.json   (others)

Football: status derived from start time + duration, unless status_override is set.
Cricket/Others: status comes ONLY from status_override (manual), default "Upcoming".
"""
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
LINKS_FILE = DATA_DIR / "links.json"

FEEDS = [
    ("selected.json",         "matchfeed.json",    "football", True),
    ("cricket-selected.json", "cricket-feed.json", "cricket",  False),
    ("other-selected.json",   "other-feed.json",   "others",   False),
]

LINK_LABELS = [
    "Smooth", "HD",
    "Link 1", "Link 2", "Link 3", "Link 4", "Link 5", "Link 6", "Link 7",
]

NEPAL = timezone(timedelta(hours=5, minutes=45))


def team_code(name: str) -> str:
    if not name:
        return "???"
    clean = name.replace("FC", "").replace("AFC", "").strip()
    words = clean.split()
    if len(words) >= 3:
        return "".join(w[0] for w in words[:3]).upper()
    return clean[:3].upper()


def iso_to_widget_time(iso: str) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.astimezone(NEPAL).strftime("%y/%m/%d %H:%M:%S")
    except Exception:
        return ""


def compute_status_football(start_iso: str, duration_hours: float, override: str | None = None) -> str:
    if override and override in ("Upcoming", "LIVE", "Ended"):
        return override
    if not start_iso:
        return "Upcoming"
    try:
        s = datetime.fromisoformat(start_iso.replace("Z", "+00:00")).timestamp()
        end = s + (duration_hours or 2.2) * 3600
        now = datetime.now(timezone.utc).timestamp()
        if now >= end:
            return "Ended"
        if now >= s:
            return "LIVE"
        return "Upcoming"
    except Exception:
        return "Upcoming"


def compute_status_manual(override: str | None) -> str:
    if override in ("Upcoming", "LIVE", "Ended"):
        return override
    return "Upcoming"


def load_links() -> dict:
    if not LINKS_FILE.exists():
        return {}
    try:
        data = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            print("[build_feed] WARNING: links.json is not an object — links ignored")
            return {}
        return data
    except Exception as e:
        print(f"[build_feed] WARNING: links.json is corrupt ({e}) — links ignored")
        return {}


def slug_for(m: dict, seen: set) -> str:
    explicit = (m.get("slug") or m.get("id") or "").strip()
    if explicit:
        base = re.sub(r"[^a-z0-9]", "", explicit.lower()) or "match"
    else:
        t1 = (m.get("team1") or "match").strip()
        base = re.sub(r"[^a-z0-9]", "", (t1.split()[0] if t1 else "match").lower()) or "match"
    cand = base
    n = 1
    while cand in seen:
        n += 1
        cand = f"{base}-{n}"
    seen.add(cand)
    return cand


def build_links_for(match_id: str, links_store: dict) -> list:
    entry = links_store.get(match_id) or {}
    out = []
    for i, label in enumerate(LINK_LABELS, start=1):
        slot = entry.get(f"link{i}")
        if isinstance(slot, dict) and slot.get("url"):
            out.append({
                "label": label,
                "type": slot.get("type") or "redirect",
                "url": slot["url"],
            })
        else:
            out.append(None)
    return out


def build_feed(selected_file: Path, out_file: Path, sport: str, has_duration: bool, links_store: dict):
    if not selected_file.exists():
        out_file.write_text('{"matches": []}', encoding="utf-8")
        print(f"[build_feed] {out_file.name}: no selected file -> empty")
        return

    try:
        sel = json.loads(selected_file.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[build_feed] WARNING: {selected_file.name} corrupt ({e}) -> empty")
        out_file.write_text('{"matches": []}', encoding="utf-8")
        return

    selected = sel.get("matches") if isinstance(sel, dict) else sel
    if not isinstance(selected, list):
        selected = []

    seen = set()
    out_matches = []

    for m in selected:
        start_iso = m.get("start") or ""
        duration = float(m.get("duration") or 2.2) if has_duration else 2.2
        match_id = slug_for(m, seen)
        status_override = m.get("status_override") or None

        if has_duration:
            status = compute_status_football(start_iso, duration, status_override)
        else:
            status = compute_status_manual(status_override)

        redirect = m.get("redirect_url") or f"https://www.yashintv.xyz/p/match-details.html?id={match_id}"
        league = m.get("league") or "Football"

        out_matches.append({
            "id": match_id,
            "team1": {
                "name": m.get("team1") or "TBD",
                "img": m.get("team1_logo") or "",
                "img_fallback": m.get("team1_logo_fallback") or m.get("team1_logo") or "",
                "code": team_code(m.get("team1") or ""),
            },
            "team2": {
                "name": m.get("team2") or "TBD",
                "img": m.get("team2_logo") or "",
                "img_fallback": m.get("team2_logo_fallback") or m.get("team2_logo") or "",
                "code": team_code(m.get("team2") or ""),
            },
            "time": iso_to_widget_time(start_iso),
            "status": status,
            "endTime": duration,
            "type": league,
            "redirectUrl": redirect,
            "links": build_links_for(match_id, links_store),
        })

    out_file.write_text(
        json.dumps({"matches": out_matches}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[build_feed] {out_file.name}: {len(out_matches)} matches")


def main():
    links_store = load_links()
    for sel_name, out_name, sport, has_duration in FEEDS:
        build_feed(DATA_DIR / sel_name, DATA_DIR / out_name, sport, has_duration, links_store)


if __name__ == "__main__":
    main()
