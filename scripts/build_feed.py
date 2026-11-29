#!/usr/bin/env python3
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SEL_FILE = DATA_DIR / "selected.json"
LINKS_FILE = DATA_DIR / "links.json"
OUT_FILE = DATA_DIR / "matchfeed.json"

# Slot -> label mapping (matches the red dashboard order)
LINK_LABELS = [
    "Smooth",
    "HD",
    "Link 1",
    "Link 2",
    "Link 3",
    "Link 4",
    "Link 5",
    "Link 6",
    "Link 7",
]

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
        nepal = dt.astimezone(timezone(timedelta(hours=5, minutes=45)))
        return nepal.strftime("%y/%m/%d %H:%M:%S")
    except Exception:
        return ""

def compute_status(start_iso: str, duration_hours: float) -> str:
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

def load_links() -> dict:
    if not LINKS_FILE.exists():
        return {}
    try:
        data = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def build_links_for(match_id: str, links_store: dict) -> list:
    """
    Build the ordered list of 9 links (Smooth, HD, Link 1..Link 7)
    for a given match id, pulling from links.json.
    Each entry: {"label": "...", "type": "...", "url": "..."} or None.
    """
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

def main():
    if not SEL_FILE.exists():
        OUT_FILE.write_text('{"matches": []}', encoding="utf-8")
        return

    try:
        sel = json.loads(SEL_FILE.read_text(encoding="utf-8"))
    except Exception:
        OUT_FILE.write_text('{"matches": []}', encoding="utf-8")
        return

    selected = sel.get("matches") if isinstance(sel, dict) else sel
    if not isinstance(selected, list):
        selected = []

    links_store = load_links()
    out_matches = []

    for m in selected:
        start_iso = m.get("start") or ""
        duration = float(m.get("duration") or 2.2)

        t1_raw = (m.get("team1") or "match").strip()
        first_word = t1_raw.split()[0].lower() if t1_raw else "match"
        first_word = re.sub(r"[^a-z0-9]", "", first_word)

        match_id = first_word
        counter = 1
        while any(x.get("id") == match_id for x in out_matches):
            counter += 1
            match_id = f"{first_word}-{counter}"

        detail_url = f"https://www.yashintv.xyz/p/match-details.html?id={match_id}"

        out_matches.append({
            "id": match_id,
            "team1": {
                "name": m.get("team1") or "TBD",
                "img": m.get("team1_logo") or "",
                "img_fallback": m.get("team1_logo_fallback") or "",
                "code": team_code(m.get("team1") or ""),
            },
            "team2": {
                "name": m.get("team2") or "TBD",
                "img": m.get("team2_logo") or "",
                "img_fallback": m.get("team2_logo_fallback") or "",
                "code": team_code(m.get("team2") or ""),
            },
            "time": iso_to_widget_time(start_iso),
            "status": compute_status(start_iso, duration),
            "endTime": duration,
            "type": m.get("league") or "Football",
            "redirectUrl": detail_url,
            # NEW: 9 ordered links (Smooth → Link 7), None where empty
            "links": build_links_for(match_id, links_store),
        })

    OUT_FILE.write_text(
        json.dumps({"matches": out_matches}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {len(out_matches)} matches.")

if __name__ == "__main__":
    main()
