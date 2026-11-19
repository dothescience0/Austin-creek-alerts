#!/usr/bin/env python3
"""
Austin Creek near Cazadero (NOAA gauge AUSC1) text alerts.

Runs every ~15 minutes (via GitHub Actions). Each run:
  1. Pulls the latest observed stage from NOAA's National Water Prediction Service API.
  2. Sends ONE daily report text at/after DAILY_HOUR (Pacific), once per day.
  3. Sends a separate ALERT text whenever the creek rises into a higher flood
     category (10ft mark / Action / Minor / Moderate / Major), and an all-clear text
     when it falls back below the 10ft mark.

State (what was already sent) is kept in state.json so you never get duplicates.
Texts are sent with Textbelt (https://textbelt.com).
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

# ---------------- Settings ----------------
GAUGE_ID = "AUSC1"
GAUGE_NAME = "Austin Creek nr Cazadero"
GAUGE_URL = "https://water.noaa.gov/gauges/AUSC1"
TIMEZONE = ZoneInfo("America/Los_Angeles")
DAILY_HOUR = int(os.environ.get("DAILY_HOUR", "7"))  # 7 = 7:00 AM Pacific

# Flood categories from NOAA's chart (feet), lowest to highest.
CATEGORIES = [
    ("10ft mark", 10.0),
    ("Action", 18.5),
    ("Minor Flooding", 21.0),
    ("Moderate Flooding", 27.0),
    ("Major Flooding", 32.0),
]
# The level must fall this far below a threshold before it counts as "dropped",
# so a creek hovering right at a line doesn't trigger a flurry of texts.
HYSTERESIS_FT = 0.3
STALE_HOURS = 3  # mention it if NOAA hasn't reported in this long

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
API = f"https://api.water.noaa.gov/nwps/v1/gauges/{GAUGE_ID}/stageflow"

# One or more numbers, separated by commas: "4155551234, 7075559876"
PHONES = [p.strip() for p in os.environ.get("ALERT_PHONE", "").split(",") if p.strip()]
TEXTBELT_KEY = os.environ.get("TEXTBELT_KEY", "")
DRY_RUN = os.environ.get("DRY_RUN", "") == "1"


# ---------------- Helpers ----------------
def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "austin-creek-alerts/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def parse_time(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def latest_points(series):
    """Return list of (datetime, stage) sorted by time, ignoring missing values."""
    pts = []
    for p in (series or {}).get("data", []) or []:
        v = p.get("primary")
        if v is None or v <= -999:
            continue
        pts.append((parse_time(p["validTime"]), float(v)))
    pts.sort()
    return pts


def category_index(stage):
    """-1 = below the lowest threshold; otherwise index into CATEGORIES."""
    idx = -1
    for i, (_, ft) in enumerate(CATEGORIES):
        if stage >= ft:
            idx = i
    return idx


def category_label(idx):
    return f"Normal (below {CATEGORIES[0][0]})" if idx < 0 else CATEGORIES[idx][0]


def next_threshold(stage):
    for name, ft in CATEGORIES:
        if stage < ft:
            return name, ft
    return None


def trend_text(pts, now_pt):
    """Compare with the reading ~3 hours earlier."""
    t_now, v_now = now_pt
    earlier = [p for p in pts if (t_now - p[0]).total_seconds() >= 3 * 3600]
    if not earlier:
        return ""
    t0, v0 = earlier[-1]
    d = v_now - v0
    if abs(d) < 0.1:
        return "steady over 3 hrs"
    return f"{'rising' if d > 0 else 'falling'} {abs(d):.1f} ft in 3 hrs"


def fmt_time(dt):
    return dt.astimezone(TIMEZONE).strftime("%-I:%M %p %a %b %-d")


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
        f.write("\n")


def _textbelt(phone, msg):
    data = urllib.parse.urlencode({"phone": phone, "message": msg, "key": TEXTBELT_KEY}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request("https://textbelt.com/text", data=data),
                                    timeout=30) as r:
            resp = json.load(r)
    except Exception as e:
        resp = {"success": False, "error": str(e)}
    print(f"Textbelt response for ...{phone[-4:]}:", resp)
    return resp


def send_text(msg):
    """Send msg to every number. Returns True if at least one text went through."""
    if DRY_RUN or not (PHONES and TEXTBELT_KEY):
        print(f"---- TEXT to {len(PHONES)} number(s) (not sent: DRY_RUN or missing secrets) ----\n"
              + msg + "\n----")
        return True
    any_ok = False
    low = None
    for phone in PHONES:
        resp = _textbelt(phone, msg)
        if resp.get("success"):
            any_ok = True
            q = resp.get("quotaRemaining")
            if q is not None:
                low = q
        else:
            print(f"ERROR sending to ...{phone[-4:]}:", resp.get("error"), file=sys.stderr)
    # Heads-up when Textbelt credit runs low (to the first number only).
    if low is not None and any(low <= t < low + len(PHONES) for t in (20, 10, 5)):
        _textbelt(PHONES[0], f"Austin Creek alerts: only {low} Textbelt texts left. Top up at textbelt.com.")
    return any_ok


# ---------------- Main ----------------
def main():
    state = load_state()
    now = datetime.now(timezone.utc)
    local_now = now.astimezone(TIMEZONE)
    today = local_now.date().isoformat()

    try:
        data = fetch_json(API)
    except Exception as e:
        print("Could not reach NOAA:", e, file=sys.stderr)
        # Still send the daily report so silence never means "fine".
        if local_now.hour >= DAILY_HOUR and state.get("last_daily") != today:
            if send_text(f"{GAUGE_NAME} daily report: NOAA data unavailable this morning ({e.__class__.__name__}). "
                         f"Check {GAUGE_URL}"):
                state["last_daily"] = today
                save_state(state)
        return

    obs = latest_points(data.get("observed"))
    if not obs:
        print("No observed data returned.", file=sys.stderr)
        return
    t_obs, stage = obs[-1]
    cat = category_index(stage)
    trend = trend_text(obs, obs[-1])
    stale = (now - t_obs).total_seconds() > STALE_HOURS * 3600

    fc = latest_points(data.get("forecast"))
    fc_peak = max(fc, key=lambda p: p[1]) if fc else None

    print(f"{fmt_time(t_obs)}: {stage:.2f} ft, category={category_label(cat)}, trend={trend}")

    # ---- Flood-category alerts ----
    alerted = state.get("alert_level", -1)
    if cat > alerted:
        name, ft = CATEGORIES[cat]
        msg = (f"⚠️ AUSTIN CREEK ALERT: {name.upper()}\n"
               f"Level {stage:.1f} ft (≥ {ft:g} ft) at {fmt_time(t_obs)}"
               + (f", {trend}" if trend else "") + ".")
        nxt = next_threshold(stage)
        if nxt:
            msg += f"\nNext: {nxt[0]} at {nxt[1]:g} ft."
        if fc_peak and fc_peak[1] > stage:
            msg += f"\nNOAA forecast peak {fc_peak[1]:.1f} ft ~{fmt_time(fc_peak[0])}."
        msg += f"\n{GAUGE_URL}"
        if send_text(msg):
            state["alert_level"] = cat
    elif cat < alerted:
        # Only step down once clearly below the line we alerted on.
        down_to = category_index(stage + HYSTERESIS_FT)
        if down_to < alerted:
            state["alert_level"] = down_to
            if down_to < 0:
                send_text(f"✅ Austin Creek back below the {CATEGORIES[0][0]} ({CATEGORIES[0][1]:g} ft): {stage:.1f} ft at {fmt_time(t_obs)}"
                          + (f", {trend}" if trend else "") + ".")

    # ---- Daily report ----
    if local_now.hour >= DAILY_HOUR and state.get("last_daily") != today:
        msg = (f"Austin Creek daily report\n"
               f"{stage:.1f} ft at {fmt_time(t_obs)}"
               + (f" ({trend})" if trend else "") + "\n"
               f"Status: {category_label(cat)}")
        nxt = next_threshold(stage)
        if nxt:
            msg += f"\n{nxt[1] - stage:.1f} ft below {nxt[0]} ({nxt[1]:g} ft)"
        if fc_peak:
            msg += f"\nForecast peak: {fc_peak[1]:.1f} ft ~{fmt_time(fc_peak[0])}"
        if stale:
            msg += f"\n(Note: NOAA's last reading is over {STALE_HOURS} hrs old.)"
        if send_text(msg):
            state["last_daily"] = today

    # Only what's been sent is saved, so the repo gets a commit roughly once a day
    # (which also keeps GitHub from pausing the schedule for inactivity).
    save_state(state)


if __name__ == "__main__":
    main()
