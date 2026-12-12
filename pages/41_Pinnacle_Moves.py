"""
📉 Pinnacle Big Moves — team totals where Pinnacle moved the line 2+ points during the day.

Reads the half-hourly snapshots (best_plays_log/snapshots/<day>/) through scripts/pinnacle_moves.py: Pinnacle's team totals. A line counts as moved when its range (highest minus lowest quote of the day) reaches the slider.
"""
import os
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts import pinnacle_moves as pm  # noqa: E402

EASTERN = ZoneInfo("America/New_York")
OWNER, REPO = "Theo1984-ai", "MLB-DASHBOARD-"


def _resolve_secret(name):
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass
    return os.environ.get(name)


GH_TOKEN = _resolve_secret("GITHUB_TOKEN")

st.set_page_config(page_title="Pinnacle Big Moves", page_icon="📉", layout="wide")
st.title("📉 Pinnacle Big Moves")
st.caption("Team totals where Pinnacle's line moved 2+ points during the day (highest quote minus "
           "lowest). Read from the half-hourly snapshots, about every 90 minutes. Pre-game lines only. Times are Eastern.")

if not GH_TOKEN:
    st.error("Missing `GITHUB_TOKEN` in secrets.")
    st.stop()


def _retry(fn, tries=3):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.6 * (i + 1))
    raise last


@st.cache_data(ttl=300, show_spinner=False)
def load_days(_token_present):
    from data import github_storage as gh
    items = _retry(lambda: gh.list_dir(GH_TOKEN, OWNER, REPO, f"{pm.LOG_DIR}/snapshots"))
    return sorted((i["name"] for i in items if i.get("type", "dir") == "dir"), reverse=True)[:7]


@st.cache_data(ttl=300, show_spinner="Reading the snapshots...")
def load_moves(_token_present, day):
    from data import github_storage as gh
    return pm.load_day(lambda path: _retry(lambda: gh.list_dir(GH_TOKEN, OWNER, REPO, path)),
                       lambda path: gh.load_json(GH_TOKEN, OWNER, REPO, path), day)


def _tip(iso):
    """Game start as 'Sat 7:30 PM' Eastern."""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(EASTERN).strftime("%a %-I:%M %p")
    except Exception:  # noqa: BLE001
        return ""


def _clock(iso):
    try:
        return datetime.fromisoformat(iso).astimezone(EASTERN).strftime("%-I:%M %p")
    except Exception:  # noqa: BLE001
        return ""


days = load_days(bool(GH_TOKEN))
if not days:
    st.info("No snapshots found yet.")
    st.stop()

c1, c2, c3 = st.columns([1, 1, 1])
day = c1.selectbox("Day", days)
min_move = c2.slider("Moved at least (points)", 1.0, 6.0, 2.0, 0.5)
c3.write("")
if c3.button("🔄 Refresh latest movement", type="primary"):
    load_days.clear()
    load_moves.clear()
    st.rerun()

by_sport = load_moves(bool(GH_TOKEN), day)
if not by_sport:
    st.info(f"No snapshots with Pinnacle lines on {day}.")
    st.stop()

newest = max((r["last_t"] for recs in by_sport.values() for r in recs.values()), default=None)
st.caption(f"Latest snapshot read: {_clock(newest)} ET. Press Refresh to pull the newest one.")
tabs = st.tabs(sorted(by_sport))
for tab, sport in zip(tabs, sorted(by_sport)):
    with tab:
        rows = [r for r in pm.big_moves(by_sport[sport], min_move)]
        total = len(by_sport[sport])
        st.write(f"**{len(rows)}** of {total} team totals moved {min_move:g}+ points on {day}.")
        if not rows:
            continue
        df = pd.DataFrame([{
            "Game": r["game"],
            "Tip-off (ET)": _tip(r["commence_time"]),
            "Team": r["who"] or "-",
            "First": r["first"],
            "Latest": r["last"],
            "Net move": r["net"],
            "Range": r["range"],
            "Direction": r["direction"],
            "High at": _clock(r["high_t"]),
            "Low at": _clock(r["low_t"]),
            "Last seen": _clock(r["last_t"]),
            "Hours to tip": None if r["hours_to_tip"] is None else round(r["hours_to_tip"], 1),
        } for r in rows])
        st.dataframe(df, use_container_width=True, hide_index=True)
        up = sum(r["direction"] == "UP" for r in rows)
        down = sum(r["direction"] == "DOWN" for r in rows)
        st.caption(f"Net direction: {up} up, {down} down, {len(rows) - up - down} round trips.")


# ── Saved history: how the big movers ended up (best_plays_log/pinnacle_moves/<day>.json, kept by the Best Plays Auto job) ──
@st.cache_data(ttl=600, show_spinner=False)
def load_history(_token_present):
    from data import github_storage as gh
    out = {}
    try:
        items = _retry(lambda: gh.list_dir(GH_TOKEN, OWNER, REPO, f"{pm.LOG_DIR}/pinnacle_moves"))
    except Exception:  # noqa: BLE001
        return out
    for item in items:
        if item["name"].endswith(".json"):
            try:
                out[item["name"][:-5]] = _retry(lambda: gh.load_json(GH_TOKEN, OWNER, REPO, f"{pm.LOG_DIR}/pinnacle_moves/{item['name']}")) or {}
            except Exception:  # noqa: BLE001
                continue
    return out


with st.expander("📚 Saved history: how the 2+ point movers ended up", expanded=False):
    from scripts import pinnacle_move_log as pml
    saved = load_history(bool(GH_TOKEN))
    hist = pml.history(saved)
    if not hist:
        st.info("No settled days saved yet. The Best Plays Auto job saves each tick and the final score; it builds up from now.")
    else:
        st.caption(f"{len(saved)} saved days. Team totals whose Pinnacle line moved 2+ points, by net direction; "
                   "the final team score vs the last pre-game line and vs the first line. Pushes count as neither.")
        st.dataframe(pd.DataFrame([{
            "Net move": d, "Team totals": h["n"],
            "Went Over last line": f"{h['over_last']} ({h['over_last'] / max(h['over_last'] + h['under_last'], 1):.0%})",
            "Went Over first line": f"{h['over_first']} ({h['over_first'] / max(h['over_first'] + h['under_first'], 1):.0%})",
            "Avg score minus last line": round(h["diff"] / h["n"], 2)} for d, h in sorted(hist.items())]),
            use_container_width=True, hide_index=True)
