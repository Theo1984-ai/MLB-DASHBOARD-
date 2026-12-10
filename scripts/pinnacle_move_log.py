"""
Pinnacle move log: every day, keep each Pinnacle team total's line "ticks" and the final score, so the big movers can be studied later.

best_plays_log/pinnacle_moves/<day>.json
  {"processed": [snapshot file names already read],
   "lines": {"<SPORT>|<game>|<team>": {"sport", "game", "who", "commence_time",
                                        "ticks": [[captured_at, line], ...],     # one entry each time the line changed (plus the first)
                                        "actual": team score once the game is final}}}
Each scheduled run reads only the snapshot files it has not seen (capped per run, so a first catch-up is spread over a few runs),
adds the ticks, then settles the finished games from ESPN's final scores (scripts.best_plays.grade_log, with a stand-in Over at
the last line just to fetch the score). Pre-game quotes only. Pure functions; storage is passed in.
"""
import re
from datetime import datetime, timedelta

from scripts import best_plays as bp

LOG_DIR = "best_plays_log"
STORE_SUB = "pinnacle_moves"
SNAP_RE = re.compile(r"([A-Z0-9]+)_(\d{4})_totals\.json")
MAX_FILES_PER_RUN = 40


def line_key(sport, game, team):
    return f"{sport}|{game}|{team}"


def add_snapshot(lines, sport, snap):
    """Add one totals snapshot's Pinnacle team totals to `lines`. Returns the number of new ticks."""
    t = (snap or {}).get("captured_at")
    if not t:
        return 0
    added = 0
    for g in snap.get("games", []):
        if g.get("started"):
            continue                    # after the start the quote is no longer a pre-game line
        for team, bd in (g.get("sides") or {}).items():
            line = ((bd or {}).get("pinnacle") or {}).get("line")
            if line is None:
                continue
            key = line_key(sport, g.get("game"), team)
            rec = lines.get(key)
            if rec is None:
                lines[key] = {"sport": sport, "game": g.get("game"), "who": team, "commence_time": g.get("commence_time"),
                              "ticks": [[t, line]]}
                added += 1
            elif rec["ticks"][-1][1] != line:
                rec["ticks"].append([t, line])
                added += 1
    return added


def summarize(rec):
    """first/last/high/low line, net move, range and the number of changes for one saved line."""
    vals = [v for _, v in rec["ticks"]]
    return {"first": vals[0], "last": vals[-1], "high": max(vals), "low": min(vals),
            "net": round(vals[-1] - vals[0], 1), "range": round(max(vals) - min(vals), 1), "changes": len(vals) - 1}


def settle(lines, now_et, fetch=None):
    """Fill 'actual' (the team's final score) on the finished games' lines. Returns the number settled."""
    todo = {k: {"sport": r["sport"], "kind": "team total", "game": r["game"], "who": r["who"], "market": "team total",
                "bet": "OVER", "commence_time": r["commence_time"],
                "first_seen": {"line": r["ticks"][-1][1], "price": -110}, "result": None}
            for k, r in lines.items() if "actual" not in r and r.get("commence_time")}
    if not todo:
        return 0
    bp.grade_log(todo, now_et, fetch=fetch or bp._get_plain, finished_after_hours=1.5)
    n = 0
    for k, rec in todo.items():
        res = rec.get("result") or {}
        if res.get("actual") is not None:
            lines[k]["actual"] = res["actual"]
            n += 1
    return n


def catch_up(day, now_et, list_names, load, save, fetch=None, log_dir=LOG_DIR, max_files=MAX_FILES_PER_RUN):
    """Read the day's new totals snapshots, add the ticks, settle finished games, save. Returns (new ticks, settled)."""
    path = f"{log_dir}/{STORE_SUB}/{day}.json"
    store = load(path) or {}
    store.setdefault("processed", [])
    store.setdefault("lines", {})
    seen = set(store["processed"])
    names = sorted((n for n in list_names(f"{log_dir}/snapshots/{day}") if SNAP_RE.fullmatch(n)
                    and n not in seen), key=lambda n: SNAP_RE.fullmatch(n).group(2))
    ticks = 0
    for name in names[:max_files]:
        sport = SNAP_RE.fullmatch(name).group(1)
        ticks += add_snapshot(store["lines"], sport, load(f"{log_dir}/snapshots/{day}/{name}") or {})
        store["processed"].append(name)
    done = settle(store["lines"], now_et, fetch)
    if names[:max_files] or done:
        save(path, store, f"Pinnacle moves {day}: {ticks} new ticks, {done} settled")
    return ticks, done


def history(days):
    """
    days: {day: store}. For the team totals that moved at least 2 points, the results by direction:
    {"UP"/"DOWN": {"n", "over_last", "over_first", "avg_vs_last"}} using only settled games (a push counts as neither).
    """
    out = {}
    for store in days.values():
        for rec in (store or {}).get("lines", {}).values():
            if "actual" not in rec:
                continue
            s = summarize(rec)
            if s["range"] < 2 or s["net"] == 0:
                continue
            a = out.setdefault("UP" if s["net"] > 0 else "DOWN",
                               {"n": 0, "over_last": 0, "under_last": 0, "over_first": 0, "under_first": 0, "diff": 0.0})
            a["n"] += 1
            a["over_last"] += rec["actual"] > s["last"]
            a["under_last"] += rec["actual"] < s["last"]
            a["over_first"] += rec["actual"] > s["first"]
            a["under_first"] += rec["actual"] < s["first"]
            a["diff"] += rec["actual"] - s["last"]
    return out
