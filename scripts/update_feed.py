#!/usr/bin/env python3
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
SITE.mkdir(exist_ok=True)
RSS_PATH = SITE / "rss.xml"
HEALTH_PATH = SITE / "health.json"

# Public WHL HockeyTech scorebar endpoint documented in a WHL API example.
BASE = "https://lscluster.hockeytech.com/feed/index.php"
PARAMS = {
    "feed": "modulekit",
    "key": os.getenv("WHL_API_KEY", "41b145a848f4bd67"),
    "site_id": os.getenv("WHL_SITE_ID", "2"),
    "client_code": "whl",
    "lang": "en",
    "view": "scorebar",
    "numberofdaysahead": os.getenv("WHL_DAYS_AHEAD", "7"),
    "numberofdaysback": os.getenv("WHL_DAYS_BACK", "7"),
    "league_code": "",
    "fmt": "json",
}

def parse_payload(raw):
    raw = raw.strip()
    # HockeyTech sometimes wraps JSON in a JavaScript callback.
    if not raw.startswith("{") and not raw.startswith("["):
        raw = re.sub(r"^[\w.$]+\s*\(", "", raw)
        raw = re.sub(r"\)\s*;?\s*$", "", raw)
    return json.loads(raw)

def find_games(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key.lower() == "scorebar" and isinstance(value, list):
                return value
        for value in obj.values():
            found = find_games(value)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = find_games(value)
            if found is not None:
                return found
    return None

def pick(row, *names, default=""):
    lower = {str(k).lower(): v for k, v in row.items()}
    for name in names:
        value = lower.get(name.lower())
        if value is not None and value != "":
            return str(value)
    return default

def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()

def fetch_games():
    url = BASE + "?" + urllib.parse.urlencode(PARAMS)
    req = urllib.request.Request(url, headers={
        "User-Agent": "WHL-Scoreboard-RSS/1.0 (GitHub Actions)",
        "Accept": "application/json,text/javascript,*/*",
    })
    with urllib.request.urlopen(req, timeout=25) as response:
        body = response.read().decode("utf-8", "replace")
    payload = parse_payload(body)
    games = find_games(payload)
    if games is None:
        raise RuntimeError("The WHL response did not contain a Scorebar array.")
    if not isinstance(games, list):
        raise RuntimeError("The WHL Scorebar value was not a list.")
    return games

def normalize(row):
    game_id = pick(row, "ID", "GameID", "GameId", "game_id")
    visitor = pick(row, "VisitorLongName", "VisitorName", "Visitor")
    home = pick(row, "HomeLongName", "HomeName", "Home")
    if not game_id or not visitor or not home:
        return None
    return {
        "id": game_id,
        "date": pick(row, "GameDate", "Date", "game_date"),
        "time": pick(row, "GameTime", "Time", "game_time"),
        "status": pick(row, "GameStatusStringLong", "GameStatusString", "GameStatus", default=""),
        "visitor": visitor,
        "visitor_code": pick(row, "VisitorCode", "VisitorTeamCode"),
        "visitor_score": pick(row, "VisitorGoals", "VisitorScore"),
        "home": home,
        "home_code": pick(row, "HomeCode", "HomeTeamCode"),
        "home_score": pick(row, "HomeGoals", "HomeScore"),
        "period": pick(row, "Period", "CurrentPeriod", "PeriodNumber"),
        "clock": pick(row, "GameClock", "Clock", "TimeRemaining"),
    }

def xml_text(parent, tag, value):
    child = ET.SubElement(parent, tag)
    child.text = clean(value)
    return child

def build_rss(games, generated):
    rss = ET.Element("rss", {"version": "2.0", "xmlns:whl": "https://whl.ca/rss/extensions"})
    channel = ET.SubElement(rss, "channel")
    xml_text(channel, "title", "WHL Scoreboard")
    xml_text(channel, "link", "https://whl.ca/")
    xml_text(channel, "description", "Western Hockey League games, schedules and scores")
    xml_text(channel, "lastBuildDate", format_datetime(generated))
    xml_text(channel, "ttl", "5")

    for g in games:
        title = f'{g["visitor"]} at {g["home"]}'
        score = ""
        if g["visitor_score"] != "" or g["home_score"] != "":
            score = f' — {g["visitor_score"] or "–"}-{g["home_score"] or "–"}'
        status = g["status"] or "Scheduled"
        item = ET.SubElement(channel, "item")
        xml_text(item, "title", title + score)
        xml_text(item, "description", f'{status} | {g["date"]} {g["time"]} | {title}{score}')
        xml_text(item, "guid", "whl-game-" + g["id"]).set("isPermaLink", "false")
        xml_text(item, "pubDate", format_datetime(generated))
        for tag, key in [
            ("gameId", "id"), ("gameDate", "date"), ("gameTime", "time"),
            ("status", "status"), ("visitor", "visitor"), ("visitorCode", "visitor_code"),
            ("visitorScore", "visitor_score"), ("home", "home"), ("homeCode", "home_code"),
            ("homeScore", "home_score"), ("period", "period"), ("clock", "clock")
        ]:
            xml_text(item, "whl:" + tag, g[key])
    return ET.ElementTree(rss)

def write_preview(games, generated, error=""):
    rows = []
    for g in games:
        score = f'{g["visitor_score"] or "–"} – {g["home_score"] or "–"}'
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                escape(g["date"] + " " + g["time"]),
                escape(g["visitor"]), escape(score), escape(g["home"]), escape(g["status"] or "Scheduled")
            )
        )
    note = f'<p class="error">Last fetch issue: {escape(error)}</p>' if error else ""
    html = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>WHL Scoreboard</title>
<style>body{font:16px Arial,sans-serif;margin:2rem;background:#101820;color:#f4f6f8}
h1{margin-bottom:.3rem}small{color:#b8c4ce}table{border-collapse:collapse;width:100%;margin-top:1rem}
th,td{padding:.7rem;text-align:left;border-bottom:1px solid #394650}th{color:#a9d6ef}
.error{color:#ffb4a9}</style>
<h1>WHL Scoreboard</h1><small>Last successful update: """ + escape(generated.isoformat()) + """ UTC</small>
""" + note + """
<table><thead><tr><th>Date / time</th><th>Away</th><th>Score</th><th>Home</th><th>Status</th></tr></thead>
<tbody>""" + "".join(rows) + """</tbody></table>
<p><a href="rss.xml" style="color:#a9d6ef">RSS feed</a> · <a href="health.json" style="color:#a9d6ef">Health</a></p>
</html>"""
    (SITE / "index.html").write_text(html, encoding="utf-8")

def main():
    now = datetime.now(timezone.utc)
    old_games = []
    if RSS_PATH.exists():
        # Keep last-good output intact if upstream fetch fails.
        pass
    try:
        raw_games = fetch_games()
        games = [g for g in (normalize(r) for r in raw_games if isinstance(r, dict)) if g]
        if not games:
            raise RuntimeError("The upstream request succeeded but returned no usable games; preserving the previous feed.")
        games.sort(key=lambda g: (g["date"], g["time"], g["visitor"], g["home"]))
        tree = build_rss(games, now)
        tree.write(RSS_PATH, encoding="utf-8", xml_declaration=True)
        health = {"ok": True, "updated_utc": now.isoformat(), "games": len(games), "source": "HockeyTech WHL scorebar"}
        HEALTH_PATH.write_text(json.dumps(health, indent=2), encoding="utf-8")
        write_preview(games, now)
        print(f"Published {len(games)} WHL games.")
    except Exception as exc:
        if not RSS_PATH.exists():
            raise
        health = {"ok": False, "last_attempt_utc": now.isoformat(), "error": str(exc), "note": "Kept last successful RSS output."}
        HEALTH_PATH.write_text(json.dumps(health, indent=2), encoding="utf-8")
        # Preserve the last generated page/feed; append error to workflow log.
        print(f"Fetch failed; preserved previous feed: {exc}", file=sys.stderr)

if __name__ == "__main__":
    main()
