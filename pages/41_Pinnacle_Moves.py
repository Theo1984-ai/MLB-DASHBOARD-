"""
📉 Pinnacle Big Moves — games and team totals where Pinnacle moved its line 2+ points during the day.

Reads the half-hourly snapshots (best_plays_log/snapshots/<day>/) through scripts/pinnacle_moves.py: Pinnacle's team totals,
game totals and spreads. A line counts as moved when its range (highest minus lowest quote of the day) reaches the slider.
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
st.caption("Team totals, game totals and spreads where Pinnacle's line moved 2+ points during the day (highest quote minus "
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


def _clock(iso):
    try:
        return datetime.fromisoformat(iso).astimezone(EASTERN).strftime("%-I:%M %p")
    except Exception:  # noqa: BLE001
        return ""


days = load_days(bool(GH_TOKEN))
if not days:
    st.info("No snapshots found yet.")
    st.stop()

c1, c2, c3 = st.columns([1, 1, 2])
day = c1.selectbox("Day", days)
min_move = c2.slider("Moved at least (points)", 1.0, 6.0, 2.0, 0.5)
markets = c3.multiselect("Lines", ["Team total", "Game total", "Spread"], default=["Team total", "Game total", "Spread"])
if st.button("🔄 Refresh"):
    load_days.clear()
    load_moves.clear()
    st.rerun()

by_sport = load_moves(bool(GH_TOKEN), day)
if not by_sport:
    st.info(f"No snapshots with Pinnacle lines on {day}.")
    st.stop()

tabs = st.tabs(sorted(by_sport))
for tab, sport in zip(tabs, sorted(by_sport)):
    with tab:
        rows = [r for r in pm.big_moves(by_sport[sport], min_move) if r["market"] in markets]
        total = len(by_sport[sport])
        st.write(f"**{len(rows)}** of {total} lines moved {min_move:g}+ points on {day}.")
        if not rows:
            continue
        df = pd.DataFrame([{
            "Line": r["market"],
            "Game": r["game"],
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
        st.caption(f"Net direction: {up} up, {down} down, {len(rows) - up - down} round trips. "
                   "Spread moves are in the home team's line (negative = home favorite).")
