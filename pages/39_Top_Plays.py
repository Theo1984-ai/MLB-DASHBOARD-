"""
⭐ Top Plays — the First Seen plays whose record has been best, in one list.

  1. Any play with 3+ books stale (pick the markets for each sport and the side; default NFL receiving yards Over)
  2. NHL shots on goal Over with 2+ books stale
  3. NBA threes Over: the core filter (line 1.5, 1-2 books stale) starred, and every other threes Over listed too
  4. NCAAB team totals (from the line alert) with a 3 or 4 point gap to Pinnacle, at -160 to -199 (Overs: -160 to -250), on BetRivers
  5. NBA triple Over watch: a player with an Over split on points, assists AND rebounds right now, read from the newest NBA
     Player Props snapshot (watch list, no proven edge; graded history and started games come from the First Seen log)

Plays come from the First Seen log (best_plays_log/first_seen/<date>.json): the current line, price and book, Pinnacle's
line, and how many soft books are stale. There is a tab for All sports and one for each sport; each has a Record
section showing how the rules have done on graded plays.
"""
import html
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts import best_plays as bp  # noqa: E402
from scripts import first_seen as fs  # noqa: E402
from scripts import injuries as injm  # noqa: E402
from scripts import top_plays as tp  # noqa: E402

EASTERN = ZoneInfo("America/New_York")
OWNER, REPO = "Theo1984-ai", "MLB-DASHBOARD-"
LOG_DIR = "best_plays_log"


def _resolve_secret(name):
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass
    return os.environ.get(name)


GH_TOKEN = _resolve_secret("GITHUB_TOKEN")

st.set_page_config(page_title="Top Plays", page_icon="⭐", layout="wide")
st.title("⭐ Top Plays")
st.caption("The plays with the best record so far, with a tab for each sport: 3+ books stale (you choose the markets "
           "for each sport and the side), NHL shots on goal Over with 2+ books stale, NBA threes Over (the core filter "
           "is line 1.5 with 1-2 books stale; the other threes are listed too), and NCAAB team "
           "totals with a 3 or 4 point gap to Pinnacle at -160 to -199 (Overs -160 to -250) on BetRivers (from the line alert). \"Books stale\" = soft books whose "
           "line is off Pinnacle's. These rules were picked after seeing the results, so keep stakes small. "
           "Times are Eastern.")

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


def _fetch_all(paths, workers=8):
    """({path: data or {}}, [paths that could not be loaded]): the files are read 8 at a time instead of one after another."""
    from data import github_storage as gh

    def one(path):
        try:
            return path, _retry(lambda: gh.load_json(GH_TOKEN, OWNER, REPO, path)) or {}, False
        except Exception:  # noqa: BLE001
            return path, {}, True

    out, failed = {}, []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for path, data, bad in ex.map(one, paths):
            out[path] = data
            if bad:
                failed.append(path)
    return out, failed


@st.cache_data(ttl=600, show_spinner=False)
def load_all(_token_present):
    """({day: {pick id: record}}, [days that could not be loaded])."""
    from data import github_storage as gh
    names = [i["name"] for i in _retry(lambda: gh.list_dir(GH_TOKEN, OWNER, REPO, f"{LOG_DIR}/{fs.LOG_SUB}"))
             if i["name"].endswith(".json")]
    data, failed = _fetch_all([f"{LOG_DIR}/{fs.LOG_SUB}/{n}" for n in names])
    out = {n[:-5]: data[f"{LOG_DIR}/{fs.LOG_SUB}/{n}"] for n in names if f"{LOG_DIR}/{fs.LOG_SUB}/{n}" not in failed}
    return out, [f.rsplit("/", 1)[1][:-5] for f in failed]


@st.cache_data(ttl=600, show_spinner=False)
def load_alerts(_token_present):
    """{day: {"<SPORT>|<key>": line alert record}} for the NCAAB and CFB team-total line alerts (best_plays_log/line_alert_results/<SPORT>).
    Only the NCAAB rule shows cards; the CFB alerts feed the forward scorecard's CFB candidate."""
    from data import github_storage as gh
    paths = []
    for sport in ("NCAAB", "CFB"):
        folder = f"{LOG_DIR}/line_alert_results/{sport}"
        try:
            items = _retry(lambda: gh.list_dir(GH_TOKEN, OWNER, REPO, folder))
        except Exception:  # noqa: BLE001
            continue
        paths += [(sport, i["name"], f"{folder}/{i['name']}") for i in items if i["name"].endswith(".json")]
    data, _failed = _fetch_all([p for _, _, p in paths])
    out = {}
    for sport, name, path in paths:
        if path in data and path not in _failed:
            out.setdefault(name[:-5], {}).update({f"{sport}|{k}": v for k, v in data[path].items()})
    return out


@st.cache_data(ttl=600, show_spinner=False)
def load_box(_token_present, today):
    """{player: [(day, threes made, threes attempted), ...]} from the saved NBA box scores of the last 14 days."""
    end = datetime.strptime(today, "%Y-%m-%d")
    paths = [f"{LOG_DIR}/nba_box/{(end - timedelta(days=i)).strftime('%Y-%m-%d')}.json" for i in range(14)]
    data, failed = _fetch_all(paths)
    for f in failed:
        data.pop(f, None)               # a day that could not be read is skipped, as before
    return dict(tp.load_recent_box(lambda path: data.get(path) or {}, today, log_dir=LOG_DIR))


@st.cache_data(ttl=120, show_spinner=False)
def load_live(_token_present, today):
    """(live NBA line splits {key: record}, snapshot time) from the newest NBA props snapshot of `today`; the log is None when
    the snapshot is older than tp.LIVE_MAX_AGE_MIN minutes (or missing)."""
    import re
    from data import github_storage as gh
    folder = f"{LOG_DIR}/snapshots/{today}"
    names = sorted(i["name"] for i in _retry(lambda: gh.list_dir(GH_TOKEN, OWNER, REPO, folder))
                   if re.fullmatch(r"NBA_\d{4}_props\.json", i["name"]))
    if not names:
        return None, None
    snap = _retry(lambda: gh.load_json(GH_TOKEN, OWNER, REPO, f"{folder}/{names[-1]}")) or {}
    t = fs._parse(snap["captured_at"])
    if (datetime.now(tz=EASTERN) - t).total_seconds() > tp.LIVE_MAX_AGE_MIN * 60:
        return None, t
    return tp.live_log(snap, t), t


@st.cache_data(ttl=600, show_spinner=False)
def load_clv(_token_present):
    """{day: {pick id: {pin_move, gap_close, close_line}}} from best_plays_log/clv (days from the forward start on)."""
    from data import github_storage as gh
    try:
        items = _retry(lambda: gh.list_dir(GH_TOKEN, OWNER, REPO, f"{LOG_DIR}/clv"))
    except Exception:  # noqa: BLE001
        return {}
    names = [i["name"] for i in items if i["name"].endswith(".json") and i["name"][:-5] >= tp.FORWARD_START]
    data, failed = _fetch_all([f"{LOG_DIR}/clv/{n}" for n in names])
    return {n[:-5]: data[f"{LOG_DIR}/clv/{n}"] for n in names if f"{LOG_DIR}/clv/{n}" not in failed}


@st.cache_data(ttl=3600, show_spinner=False)
def load_rosters(_token_present):
    """{sport: {team: {"names": [...]}}} from best_plays_log/rosters (used to show which team a player is on)."""
    sports = ("NBA", "NHL", "NFL", "CFB", "NCAAB")
    data, _failed = _fetch_all([f"{LOG_DIR}/rosters/{sp}.json" for sp in sports])
    return {sp: data.get(f"{LOG_DIR}/rosters/{sp}.json") or {} for sp in sports}


@st.cache_data(ttl=600, show_spinner=False)
def load_injuries(_token_present):
    sports = list(injm.PATHS)
    data, _failed = _fetch_all([f"{LOG_DIR}/injuries/{sp}.json" for sp in sports])
    return {sp: data.get(f"{LOG_DIR}/injuries/{sp}.json") or {} for sp in sports}


if st.button("🔄 Refresh", key="tp_refresh",
             help="Reload the latest saved plays and injuries now. New snapshots are saved about every 30 minutes; "
                  "this doesn't use any odds credits."):
    load_all.clear()
    load_alerts.clear()
    load_box.clear()
    load_live.clear()
    load_clv.clear()
    load_rosters.clear()
    load_injuries.clear()

try:
    logs, failed_days = load_all(True)
except Exception as e:  # noqa: BLE001
    st.error(f"Couldn't load the First Seen logs: {e}")
    st.stop()
if failed_days:
    load_all.clear()
    st.warning("Couldn't load " + ", ".join(sorted(failed_days)) + " (GitHub had a temporary error). Reload to retry.")
if not logs:
    st.info("Nothing logged yet. It fills in after the next snapshot.")
    st.stop()
try:
    injuries = load_injuries(True)
except Exception:  # noqa: BLE001
    injuries = {}

try:
    rosters = load_rosters(True)
except Exception:  # noqa: BLE001
    rosters = {}


def team_of(r):
    """Team a player prop's player is on ('' for team totals or when the rosters can't tell)."""
    if r.get("_alert") or r.get("market") == "team total":
        return ""
    try:
        return tp.player_team(rosters.get(r["sport"]) or {}, r["game"], r["who"])
    except Exception:  # noqa: BLE001
        return ""


def team_pill(r):
    """A bold team label to show right after a player's name (the game line below shows both teams); '' when the team isn't known."""
    team = team_of(r)
    if not team:
        return ""
    return (f'<span style="background:#166534;color:#fff;font-size:11px;font-weight:700;padding:1px 8px;border-radius:10px;'
            f'margin-left:8px;white-space:nowrap;">{html.escape(team)}</span>')


now = datetime.now(tz=EASTERN)
all_recs = [r for d in sorted(logs) for r in logs[d].values()]
graded = [r for r in all_recs if (r.get("result") or {}).get("outcome") in ("win", "loss")]
pct = lambda a, b: f"{100 * a / (a + b):.0f}%" if a + b else "-"
try:
    _alerts = load_alerts(True)
except Exception:  # noqa: BLE001
    _alerts = {}
alert_recs = []
for _d in sorted(_alerts):
    for _r in _alerts[_d].values():
        try:
            alert_recs.append(tp.alert_to_rec(_r))
        except Exception:  # noqa: BLE001
            continue
alert_graded = [r for r in alert_recs if (r.get("result") or {}).get("outcome") in ("win", "loss")]
try:
    _latest = max(fs._parse((r.get("last_seen") or r["first_seen"])["t"]) for r in all_recs).astimezone(EASTERN)
    st.caption(f"Newest snapshot in the log: {_latest.strftime('%a %I:%M %p').replace(' 0', ' ')} ET "
               f"({int((now - _latest).total_seconds() // 60)} min ago). Page loaded {now.strftime('%I:%M %p').lstrip('0')} ET.")
except Exception:  # noqa: BLE001
    pass


def _stale_txt(n):
    return f"{n} book{'s' if n != 1 else ''} stale"


# ── Rule 1 controls (markets per sport, one side for all) ───────────────────
SPORT_TABS = [("NFL", "NFL 🏈"), ("NHL", "NHL 🏒"), ("NBA", "NBA 🏀"), ("NCAAB", "NCAAB 🏀"), ("CFB", "CFB 🎓")]
DEFAULT_MARKETS = {"NFL": ["reception_yds"]}          # the one 3+ stale group that has been clearly positive
sports_seen = {r["sport"] for r in all_recs} | {r["sport"] for r in alert_recs}
markets_by_sport = {}
with st.expander("⚙️ Rule 1: 3+ books stale — choose the markets for each sport and the side", expanded=False):
    side = st.radio("Side", ["Over", "Under", "Both"], index=0, horizontal=True, key="tp_side")
    for sp, label in SPORT_TABS:
        pool = sorted({r["market"] for r in all_recs if r["sport"] == sp and tp.peak(r) >= tp.STALE_MIN})
        markets_by_sport[sp] = st.multiselect(label, pool, default=[m for m in DEFAULT_MARKETS.get(sp, []) if m in pool],
                                              key=f"tp_markets_{sp}")
    st.caption("Default = NFL receiving yards Over, the only 3+ stale group that has been clearly positive. Other "
               "sports start empty (NHL shots and NBA threes have their own rules). Each tab's Record section shows "
               "every market with 3+ books stale so you can see where the rule has and hasn't worked.")


def passes(r):
    """Rules this record passes, using each sport's chosen markets."""
    return tp.matches(r, sports=(r["sport"],), markets=tuple(markets_by_sport.get(r["sport"], [])), side=side)


def get_box_hist():
    """The NBA box score history, read only when an NBA threes card needs it (last-5 form); cached for 10 minutes."""
    try:
        return load_box(True, now.strftime("%Y-%m-%d"))
    except Exception:  # noqa: BLE001
        return {}

c1, c2, c3 = st.columns(3)
show_started = c1.checkbox("Include games already started", value=False, key="tp_started")
core_only = c2.checkbox("NBA threes: only the core filter (line 1.5, 1-2 stale)", value=False, key="tp_core_only",
                        help="Off = every NBA threes Over is listed, with the core ones starred.")
sort_by = c3.radio("Sort", ["Tip-off time", "Biggest gap"], horizontal=True, key="tp_sort")

# Open plays (and, if asked, started ones) from yesterday's and later logs.
horizon = (now - timedelta(days=1)).strftime("%Y-%m-%d")
items = []
for d in sorted(logs):
    if d < horizon:
        continue
    for r in logs[d].values():
        rules = passes(r)
        if not rules:
            continue
        if core_only and rules == [tp.RULE_NBA_ALL]:        # an NBA threes Over that is not in the core filter
            continue
        tip = fs._parse(r["commence_time"]).astimezone(EASTERN)
        if tip <= now and not show_started:
            continue
        items.append({"r": r, "rules": rules, "tip": tip, "l": r.get("last_seen") or r["first_seen"]})
# Triple Over watch (points + assists + rebounds Overs, same player): open games come from the newest Player Props snapshot,
# so only players with all three splits right now show; games already started (if ticked) come from the First Seen log, with
# their results. If there is no fresh snapshot, the First Seen log is used for open games too.
try:
    live_tri_log, live_time = load_live(True, now.strftime("%Y-%m-%d"))
except Exception:  # noqa: BLE001
    live_tri_log, live_time = None, None
if live_tri_log is not None:
    st.caption("Triple Over watch: live from the NBA Player Props snapshot taken "
               f"{live_time.astimezone(EASTERN).strftime('%I:%M %p').lstrip('0')} ET.")
else:
    st.caption("Triple Over watch: no fresh NBA Player Props snapshot, so it uses the First Seen log (a leg may have closed).")
_trip_sources = []
if live_tri_log is not None:
    _trip_sources.append((live_tri_log, False))
for d in sorted(logs):
    if d >= horizon:
        _trip_sources.append((logs[d], True))
for _src, _from_log in _trip_sources:
    for (_game, _who), legs in tp.triples(_src).items():
        r = legs["points"]
        tip = fs._parse(r["commence_time"]).astimezone(EASTERN)
        started = tip <= now
        if _from_log and live_tri_log is not None and not started:
            continue                                    # open games come from the live snapshot, not the log
        if started and not show_started:
            continue
        items.append({"r": r, "rules": [tp.RULE_TRIPLE], "tip": tip, "l": r.get("last_seen") or r["first_seen"],
                      "triple": legs})
for r in alert_recs:                                   # NCAAB team-total line alerts that pass the rule
    rules = passes(r)
    if not rules:
        continue
    tip = fs._parse(r["commence_time"]).astimezone(EASTERN)
    if tip <= now and not show_started:
        continue
    if tip.strftime("%Y-%m-%d") < horizon:
        continue
    items.append({"r": r, "rules": rules, "tip": tip, "l": r["last_seen"]})
if sort_by == "Biggest gap":
    items.sort(key=lambda x: (-x["l"]["gap"], x["tip"]))
else:
    items.sort(key=lambda x: (x["tip"], x["r"]["game"], -x["l"]["gap"], x["r"]["who"]))   # earliest first, a game's plays together


def render_triple(x):
    """Card for a triple Over (watch list): the player's Over plays on points, assists and rebounds."""
    legs, tip = x["triple"], x["tip"]
    r = x["r"]
    e = injm.play_injury(injuries, {**r, "line": x["l"]["line"]})
    parts = []
    for m, label in (("points", "PTS"), ("assists", "AST"), ("rebounds", "REB")):
        rec = legs[m]
        l = rec.get("last_seen") or rec["first_seen"]
        res = rec.get("result") or {}
        out = res.get("outcome")
        mark = ""
        if out in ("win", "loss"):
            colour = "#15803d" if out == "win" else "#b91c1c"
            actual = f' {res["actual"]:g}' if isinstance(res.get("actual"), (int, float)) else ""
            mark = f' <strong style="color:{colour};">{out.upper()}{actual}</strong>'
        parts.append(f'<div style="font-size:13px;"><strong>{label}</strong> Over {l["line"]} @ '
                     f'{html.escape(bp.BOOK_DISPLAY.get(l["book"], l["book"]))} {l["price"]:+d} '
                     f'<span style="color:#6b7280;font-size:11px;">({_stale_txt(tp.peak(rec))})</span>{mark}</div>')
    st.markdown(
        f'<div style="background:#eff6ff;border:1.5px solid #93c5fd;border-radius:8px;padding:10px 14px;margin-bottom:6px;color:#111827;">'
        f'<div style="display:flex;justify-content:space-between;align-items:baseline;">'
        f'<span style="font-size:14px;font-weight:700;">{html.escape(r["who"])}{injm.badge(e)}{team_pill(r)}</span>'
        f'<span style="font-size:11px;color:#6b7280;white-space:nowrap;">{tip.strftime("%a %I:%M %p")} ET</span></div>'
        f'<div style="font-size:11px;color:#6b7280;">{html.escape(r["game"])} · NBA 🏀</div>'
        f'<div style="margin:4px 0;"><span style="background:#2563eb;color:#fff;font-size:10px;font-weight:700;padding:1px 7px;'
        f'border-radius:3px;">👀 Triple Over watch</span> <span style="font-size:11px;color:#6b7280;">points, assists and rebounds '
        f'all have an Over split. No proven edge: see the Record.</span></div>' + "".join(parts) + '</div>',
        unsafe_allow_html=True)


def render_cards(sport):
    """Cards for `sport` (None = every sport)."""
    mine = [x for x in items if sport is None or x["r"]["sport"] == sport]
    counts = {name: sum(name in x["rules"] for x in mine) for name in tp.RULES}
    m1, m2, m3 = st.columns(3)
    m1.metric(tp.RULE_STALE, counts[tp.RULE_STALE])
    m2.metric(tp.RULE_NHL, counts[tp.RULE_NHL])
    m3.metric(tp.RULE_NCAAB, counts[tp.RULE_NCAAB])
    counts[tp.RULE_TRIPLE] = sum(tp.RULE_TRIPLE in x["rules"] for x in mine)
    m4, m5, m6 = st.columns(3)
    m4.metric(tp.RULE_NBA, counts[tp.RULE_NBA])
    m5.metric(tp.RULE_NBA_ALL, counts[tp.RULE_NBA_ALL])
    m6.metric("👀 " + tp.RULE_TRIPLE, counts[tp.RULE_TRIPLE])
    m7, _, _ = st.columns(3)
    m7.metric(tp.RULE_NHL_POINTS + " (not proven)", counts[tp.RULE_NHL_POINTS])
    if not mine:
        st.info("No open plays match right now. The line splits close as game time gets near, and new ones show up "
                "after each snapshot (about every 30 minutes).")
    for x in mine:
        if x.get("triple"):
            render_triple(x)
            continue
        r, l, tip = x["r"], x["l"], x["tip"]
        res = r.get("result") or {}
        out = res.get("outcome")
        started = tip <= now
        if out in ("win", "loss"):
            rc = "#15803d" if out == "win" else "#b91c1c"
            badge = (f'<span style="background:{rc};color:#fff;font-size:10px;font-weight:700;padding:1px 6px;'
                     f'border-radius:3px;margin-right:6px;">{out.upper()}'
                     f'{" " + format(res["actual"], "g") if isinstance(res.get("actual"), (int, float)) else ""}</span>')
        elif started:
            badge = ('<span style="background:#9ca3af;color:#fff;font-size:10px;font-weight:700;padding:1px 6px;'
                     'border-radius:3px;margin-right:6px;">STARTED</span>')
        else:
            badge = ""
        shown = [n for n in x["rules"] if not (n == tp.RULE_NBA_ALL and tp.RULE_NBA in x["rules"])]
        rule_html = "".join(
            (f'<span style="background:#6b7280;color:#fff;font-size:10px;font-weight:700;padding:1px 7px;'
             f'border-radius:3px;">{html.escape(n)} ({"not core" if n == tp.RULE_NBA_ALL else "not proven"})</span>')
            if n in (tp.RULE_NBA_ALL, tp.RULE_NHL_POINTS) else
            (f'<span style="background:#15803d;color:#fff;font-size:10px;font-weight:700;'
             f'padding:1px 7px;border-radius:3px;">⭐ {html.escape(n)}</span>') for n in shown)
        note = tp.form_note(get_box_hist(), r, tip.strftime("%Y-%m-%d")) if r["sport"] == "NBA" and r["market"] == "threes" else ""
        e = injm.play_injury(injuries, {**r, "line": l["line"]})
        inj_html = injm.badge(e)
        book = bp.BOOK_DISPLAY.get(l["book"], l["book"])
        st.markdown(
            f'<div style="background:#f0fdf4;border:1.5px solid #86efac;border-radius:8px;padding:10px 14px;'
            f'margin-bottom:6px;color:#111827;">'
            f'<div style="display:flex;justify-content:space-between;align-items:baseline;">'
            f'<span style="font-size:14px;font-weight:700;">{html.escape(r["who"])}{inj_html}{team_pill(r)}</span>'
            f'<span style="font-size:11px;color:#6b7280;white-space:nowrap;">{badge}'
            f'{tip.strftime("%a %I:%M %p")} ET</span></div>'
            f'<div style="font-size:11px;color:#6b7280;">{html.escape(r["game"])} · {bp.SPORTS[r["sport"]]["label"]}</div>'
            f'<div style="display:flex;align-items:baseline;gap:10px;margin:2px 0;flex-wrap:wrap;">'
            f'<span style="font-size:11px;color:#6b7280;">{html.escape(r["market"].replace("_", " "))}</span>'
            f'<span style="font-size:18px;font-weight:800;color:#15803d;">{r["bet"]} {l["line"]}</span>'
            f'<span style="font-size:13px;">@ <strong>{html.escape(book)}</strong> {l["price"]:+d}</span>'
            f'{rule_html}</div>'
            f'<div style="font-size:11px;color:#6b7280;">Pinnacle {l["pin_line"]} · gap {l["gap"]} · '
            + ("line alert (team total) · check the price first" if r.get("_alert") else
               f'{_stale_txt(tp.peak(r))} of {l["n_books"]} · check the price and lineups first')
            + (f' · {html.escape(note)}' if note else '')
            + '</div></div>',
            unsafe_allow_html=True)


def render_record(sport):
    """Each rule's record on graded plays of `sport` (None = every sport), then the 3+ stale breakdown by market."""
    mine = [r for r in graded if sport is None or r["sport"] == sport]
    st.markdown(f"**{len(mine)} graded plays** across {len(logs)} days. Groups under 30 plays are too small to trust.")
    groups = defaultdict(list)
    for r in mine + [a for a in alert_graded if sport is None or a["sport"] == sport]:
        for name in passes(r):
            groups[name].append(r)
    rows = []
    for name in tp.RULES:
        if sport is not None and ((name in (tp.RULE_NHL, tp.RULE_NHL_POINTS) and sport != "NHL")
                                  or (name in (tp.RULE_NBA, tp.RULE_NBA_ALL) and sport != "NBA")
                                  or (name == tp.RULE_NCAAB and sport != "NCAAB")
                                  or (name == tp.RULE_STALE and not markets_by_sport.get(sport))):
            continue
        s = tp.record(groups.get(name, []))
        rows.append({"Rule": name, "Plays": s["n"], "W-L": f"{s['w']}-{s['l']}", "Win %": pct(s["w"], s["l"]),
                     "Units": round(s["units"], 1), "ROI %": round(100 * s["units"] / s["n"], 1) if s["n"] else 0.0,
                     "Sample": "small" if s["n"] < 30 else ""})
    if sport in (None, "NBA"):
        t = tp.triple_record(logs)
        n = t["w"] + t["l"]
        rows.append({"Rule": "👀 " + tp.RULE_TRIPLE + " (all 3 legs)", "Plays": n, "W-L": f"{t['w']}-{t['l']}",
                     "Win %": pct(t["w"], t["l"]), "Units": round(t["units"], 1),
                     "ROI %": round(100 * t["units"] / n, 1) if n else 0.0, "Sample": "small" if t["days"] < 30 else ""})
        st.caption(f"Triple Over watch: {t['days']} player-days so far; all three Overs hit the same night in {t['all3']}.")
    st.markdown("#### Each rule on graded plays (with your Rule 1 choices)")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    brow = []
    for (sp, mk), recs in sorted(tp.stale_breakdown(mine, side).items(), key=lambda kv: -len(kv[1])):
        s = tp.record(recs)
        if s["n"]:
            brow.append({"Sport": sp, "Market": mk, "Plays": s["n"], "W-L": f"{s['w']}-{s['l']}",
                         "Win %": pct(s["w"], s["l"]), "Units": round(s["units"], 1),
                         "ROI %": round(100 * s["units"] / s["n"], 1), "Sample": "small" if s["n"] < 30 else ""})
    st.markdown(f"#### 3+ books stale, {side.lower()} side: where it has and hasn't worked")
    if brow:
        st.dataframe(pd.DataFrame(brow), hide_index=True, use_container_width=True)
    else:
        st.info("No graded plays yet.")


def render_scorecard():
    """Forward scorecard: each frozen rule (and each later candidate) judged only on plays first seen from its start day on."""
    st.markdown(f"### 📈 Forward scorecard (plays first seen from {tp.FORWARD_START} on)")
    st.caption("The three rules were frozen on that day, so only plays from then on count: no cherry-picking. "
               "The 🧪 candidates were added later (the two CFB ones from Nov 21, NHL points Over from Nov 28) and count only "
               "from their own start day. "
               f"A verdict needs {tp.FORWARD_MIN} graded plays. The range is a 95% confidence range for the win rate; "
               "if it includes the break-even rate, we can't tell luck from edge yet.")
    try:
        clv_all = load_clv(True)
    except Exception:  # noqa: BLE001
        clv_all = {}
    clv = {pid: v for d in clv_all.values() for pid, v in d.items()}
    recs = defaultdict(list)
    for d in sorted(logs):
        for pid, r in logs[d].items():
            for name in tp.matches(r) + tp.candidate_matches(r):
                if name in tp.FORWARD_RULES + tp.CANDIDATE_RULES:
                    recs[name].append({**r, "_id": pid})
    for r in alert_recs:
        for name in tp.matches(r) + tp.candidate_matches(r):
            if name in tp.FORWARD_RULES + tp.CANDIDATE_RULES:
                recs[name].append(r)
    rows = []
    for name in tp.FORWARD_RULES + tp.CANDIDATE_RULES:
        x = tp.scorecard_row(tp.forward_recs(recs.get(name, []), tp.forward_start(name)), clv)
        rows.append({"Rule": ("🧪 " if name in tp.CANDIDATE_RULES else "") + name, "Since": tp.forward_start(name),
                     "Graded": x["n"], "Open": x["open"], "W-L": f"{x['w']}-{x['l']}",
                     "Win %": f"{100 * x['win']:.0f}%" if x["n"] else "-",
                     "95% range": f"{100 * x['lo']:.0f}-{100 * x['hi']:.0f}%" if x["n"] else "-",
                     "Break-even": f"{100 * x['be']:.0f}%" if x["n"] else "-",
                     "Units": round(x["units"], 1), "ROI %": round(x["roi"], 1) if x["n"] else 0.0,
                     "Beat the close": (f"{100 * x['beat_close']:.0f}% of {x['n_clv']}"
                                        if x["beat_close"] is not None else "-"),
                     "Verdict": x["verdict"]})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("Beat the close = our number was still better than Pinnacle's final line (needs the game to have started; "
               "not tracked for NCAAB line alerts).")


with st.expander("📈 Forward scorecard: the frozen rules, new plays only", expanded=True):
    render_scorecard()

def render_day():
    """📅 Past days: pick a day and see that day's plays (every rule, with your Rule 1 choices) with their results."""
    from datetime import date as _date
    avail = sorted(set(logs) | set(_alerts))
    if not avail:
        st.info("No days logged yet.")
        return
    lo, hi = _date.fromisoformat(avail[0]), _date.fromisoformat(avail[-1])
    want = _date.fromisoformat((now - timedelta(days=1)).strftime("%Y-%m-%d"))
    day = st.date_input("Day", value=min(max(want, lo), hi), min_value=lo, max_value=hi, key="tp_day").strftime("%Y-%m-%d")
    recs = list(logs.get(day, {}).values())
    for a in _alerts.get(day, {}).values():
        try:
            recs.append(tp.alert_to_rec(a))
        except Exception:  # noqa: BLE001
            continue
    sport_pick = st.radio("Sport", ["All"] + [sp for sp, _ in SPORT_TABS], horizontal=True, key="tp_day_sport")
    rows, by = [], defaultdict(list)
    for r in sorted(recs, key=lambda r: (r["commence_time"], r["game"], r["who"])):
        if sport_pick != "All" and r["sport"] != sport_pick:
            continue
        rules = passes(r)
        if not rules:
            continue
        f = r["first_seen"]
        l = r.get("last_seen") or f
        res = r.get("result") or {}
        out = res.get("outcome")
        for name in rules:
            by[name].append(r)
        rows.append({"Tip (ET)": fs._parse(r["commence_time"]).astimezone(EASTERN).strftime("%I:%M %p").lstrip("0"),
                     "Sport": r["sport"], "Team": team_of(r),
                     "Play": f"{r['who']} {r['market']} {r['bet'].title()} {l['line']}" if not r.get("_alert")
                             else f"{r['who']} team total {r['bet'].title()} {f['line']}",
                     "Price": f"{l['price']:+d} {bp.BOOK_DISPLAY.get(l['book'], l['book'])}",
                     "Edge": f"{tp.peak(r)} stale" if not r.get("_alert") else f"gap {f['gap']}",
                     "Result": {"win": "✅ win", "loss": "❌ loss"}.get(out, out or "open"),
                     "Actual": res.get("actual"),
                     "Units": round(res.get("profit") or 0.0, 2) if out == "win" else (-1.0 if out == "loss" else None),
                     "Rules": ", ".join(rules)})
    if not rows:
        st.info(f"No plays passed your rules on {day}.")
        return
    summ = []
    for name in tp.RULES:
        if by.get(name):
            s_ = tp.record(by[name])
            summ.append({"Rule": name, "Plays": len(by[name]), "W-L": f"{s_['w']}-{s_['l']}", "Win %": pct(s_["w"], s_["l"]),
                         "Units": round(s_["units"], 1),
                         "ROI %": round(100 * s_["units"] / s_["n"], 1) if s_["n"] else 0.0,
                         "Open": len(by[name]) - s_["n"]})
    st.markdown(f"#### {day}: record by rule")
    st.dataframe(pd.DataFrame(summ), hide_index=True, use_container_width=True)
    st.markdown("#### Every play that day")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("A play can pass several rules. Units are at the saved price (win = profit, loss = -1). Open = not graded yet.")


n_open = lambda sp: sum(1 for x in items if sp is None or x["r"]["sport"] == sp)
tabs = st.tabs([f"All ({n_open(None)})"] + [f"{label} ({n_open(sp)})" for sp, label in SPORT_TABS] + ["📅 Past days"])
with tabs[-1]:
    render_day()
for tab, sport in zip(tabs[:-1], [None] + [sp for sp, _ in SPORT_TABS]):
    with tab:
        if sport is not None and sport not in sports_seen:
            st.info(f"No {sport} plays logged yet.")
            continue
        render_cards(sport)
        with st.expander("📊 Record", expanded=False):
            render_record(sport)
