#!/usr/bin/env python3
"""
Austin Creek near Cazadero (NOAA gauge AUSC1) text alerts.

Runs every ~15 minutes (via GitHub Actions). Each run:
  1. Pulls the latest observed stage from NOAA's National Water Prediction Service API.
  2. Sends ONE daily report text at/after DAILY_HOUR (Pacific), once per day.
  3. Sends a separate ALERT text whenever the creek rises into a higher flood
     category (10ft mark / Action / Minor / Moderate / Major), and an all-clear text
     when it falls back below the 10ft mark.
  4. Checks NOAA's forecast for the Russian River at Guerneville (GUEC1). Austin Creek
     has no forecast of its own, but its peaks track Guerneville's closely (2008-2026
     storm history), so a big forecast crest there is an early heads-up for the creek.

State (what was already sent) is kept in state.json so you never get duplicates.
Texts are sent with Textbelt (https://textbelt.com).
"""

import json
import re
import math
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

# ---- Russian River at Guerneville forecast heads-up ----
# Forecast crest levels (ft at GUEC1) that trigger a heads-up text, lowest to highest.
#   22 ft: about a 75% chance Austin Creek tops 10 ft.
#   32 ft (Guerneville flood stage): Austin Creek topped 12 ft every time, 15 ft 9 times in 10.
GUERNEVILLE_ID = "GUEC1"
GUERNEVILLE_URL = "https://water.noaa.gov/gauges/GUEC1"
GUERNEVILLE_TRIGGERS = [
    ("Heads-up", 22.0),
    ("Strong warning", 32.0),
]
# The heads-up resets (so the next storm can trigger it again) once both the forecast
# crest and the current Guerneville level are below this.
GUERNEVILLE_RESET_FT = 20.0
GUERNEVILLE_API = f"https://api.water.noaa.gov/nwps/v1/gauges/{GUERNEVILLE_ID}/stageflow"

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
    # Textbelt refuses any text containing a link unless the key is verified.
    msg = re.sub(r"https?://\S+", "", msg).strip()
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
        _textbelt(PHONES[0], f"Austin Creek alerts: only {low} Textbelt texts left. Top up on the Textbelt website.")
    return any_ok


# ---------------- Guerneville forecast ----------------
def austin_odds_10ft(crest):
    """Chance Austin Creek reaches 10 ft, given a Guerneville crest (fit to 85 crests, 2009-2026)."""
    return 1 / (1 + math.exp(-(-6.533 + 0.3423 * crest)))


def austin_peak_estimate(crest):
    """Typical Austin Creek peak for a Guerneville crest (usually within about ±2 ft)."""
    return 0.32 * crest + 5.3


def guerneville_forecast(now):
    """Return (crest_time, crest_ft, current_ft) or None if NOAA has no usable forecast."""
    data = fetch_json(GUERNEVILLE_API)
    obs = latest_points(data.get("observed"))
    fc = [p for p in latest_points(data.get("forecast")) if p[0] >= now]
    if not fc:
        return None
    crest = max(fc, key=lambda p: p[1])
    return crest[0], crest[1], (obs[-1][1] if obs else None)


def guerneville_level(crest_ft):
    idx = -1
    for i, (_, ft) in enumerate(GUERNEVILLE_TRIGGERS):
        if crest_ft >= ft:
            idx = i
    return idx


def check_guerneville(state, now):
    """Send a heads-up text when the Guerneville forecast crest reaches a trigger level.
    Returns the forecast (for the daily report) or None. Never stops the Austin Creek checks."""
    try:
        gf = guerneville_forecast(now)
    except Exception as e:
        print("Could not get Guerneville forecast:", e, file=sys.stderr)
        return None
    if not gf:
        print("No current Guerneville forecast.")
        return None
    t_crest, crest, current = gf
    print(f"Guerneville forecast crest {crest:.1f} ft ~{fmt_time(t_crest)} (now {current} ft)")

    level = guerneville_level(crest)
    sent = state.get("guerneville_level", -1)
    if level > sent:
        name = GUERNEVILLE_TRIGGERS[level][0]
        odds = round(austin_odds_10ft(crest) * 100)
        est = austin_peak_estimate(crest)
        msg = (f"🌧️ AUSTIN CREEK {name.upper()} (from river forecast)\n"
               f"NOAA forecasts the Russian River at Guerneville to crest {crest:.1f} ft ~{fmt_time(t_crest)}.\n"
               f"Past storms like this: about {min(odds, 99)}% chance Austin Creek tops 10 ft, "
               f"typical peak around {est - 2:.0f}-{est + 2:.0f} ft. "
               f"Austin Creek usually peaks about a day before Guerneville crests.")
        if send_text(msg):
            state["guerneville_level"] = level
    elif sent >= 0 and crest < GUERNEVILLE_RESET_FT and (current is None or current < GUERNEVILLE_RESET_FT):
        state["guerneville_level"] = -1  # storm has passed; the next one can trigger again
    return gf


# ---------------- Main ----------------
def main():
    state = load_state()
    now = datetime.now(timezone.utc)
    local_now = now.astimezone(TIMEZONE)
    today = local_now.date().isoformat()

    # ---- Guerneville forecast heads-up (runs even if the Austin Creek gauge is down) ----
    gf = check_guerneville(state, now)

    try:
        data = fetch_json(API)
    except Exception as e:
        print("Could not reach NOAA:", e, file=sys.stderr)
        # Still send the daily report so silence never means "fine".
        if local_now.hour >= DAILY_HOUR and state.get("last_daily") != today:
            if send_text(f"{GAUGE_NAME} daily report: NOAA data unavailable this morning ({e.__class__.__name__}). "
                         f"Check NOAA gauge {GAUGE_ID} online."):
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
               f"Level {stage:.1f} ft (threshold {ft:g} ft) at {fmt_time(t_obs)}"
               + (f", {trend}" if trend else ""))
        nxt = next_threshold(stage)
        if nxt:
            msg += f"\nNext level up: {nxt[0]} at {nxt[1]:g} ft"
        if fc_peak and fc_peak[1] > stage:
            msg += f"\nNOAA forecast peak {fc_peak[1]:.1f} ft around {fmt_time(fc_peak[0])}"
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
        if gf and gf[1] >= 15:
            msg += (f"\nGuerneville forecast crest: {gf[1]:.1f} ft ~{fmt_time(gf[0])} "
                    f"(~{min(round(austin_odds_10ft(gf[1]) * 100), 99)}% chance Austin Creek tops 10 ft)")
        if stale:
            msg += f"\n(Note: NOAA's last reading is over {STALE_HOURS} hrs old.)"
        if send_text(msg):
            state["last_daily"] = today

    # Only what's been sent is saved, so the repo gets a commit roughly once a day
    # (which also keeps GitHub from pausing the schedule for inactivity).
    save_state(state)


if __name__ == "__main__":
    main()
