"""
Pinnacle Big Moves: games and team totals where Pinnacle's line moved a lot during one day.

Reads the half-hourly snapshots in best_plays_log/snapshots/<day>/<SPORT>_<hhmm>_{totals,game}.json:
  totals  -> Pinnacle's team total for each team   (sides[team]["pinnacle"]["line"])
  game    -> Pinnacle's game total and spread      (ctx["total"]["line"], ctx["spread"][home]["line"])
For each line it keeps the first and the latest quote of the day plus the highest and lowest. A line "moved" when its range
(highest minus lowest) is at least `min_move`; the net move is latest minus first. Pure functions, no Streamlit.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

LOG_DIR = "best_plays_log"
KINDS = ("totals", "game")
_NAME = re.compile(r"^([A-Z0-9]+)_(\d{4})_(totals|game)\.json$")


def list_files(list_dir, day):
    """{sport: {kind: [(hhmm, path), ...]}} for one snapshot day, each list in time order."""
    out = {}
    for item in list_dir(f"{LOG_DIR}/snapshots/{day}") or []:
        m = _NAME.match(item["name"])
        if m:
            sport, hhmm, kind = m.groups()
            out.setdefault(sport, {}).setdefault(kind, []).append((hhmm, f"{LOG_DIR}/snapshots/{day}/{item['name']}"))
    for kinds in out.values():
        for lst in kinds.values():
            lst.sort()
    return out


def pick_files(files, stride=3):
    """Every `stride`-th snapshot plus the first and the last, so the page reads about a third of the day's files."""
    if len(files) <= 2:
        return list(files)
    keep = {0, len(files) - 1} | set(range(0, len(files), stride))
    return [files[i] for i in sorted(keep)]


def _quotes(snap, kind):
    """[(line key, game, who, commence_time, line)] for the Pinnacle lines in one snapshot."""
    out = []
    for g in (snap or {}).get("games", []):
        if g.get("started"):
            continue                    # after the start the quote is no longer a pre-game line
        game, ct = g.get("game"), g.get("commence_time")
        if kind == "totals":
            for team, bd in (g.get("sides") or {}).items():
                line = ((bd or {}).get("pinnacle") or {}).get("line")
                if line is not None:
                    out.append((("Team total", game, team), game, team, ct, line))
        else:
            ctx = g.get("ctx") or {}
            line = (ctx.get("total") or {}).get("line")
            if line is not None:
                out.append((("Game total", game, ""), game, "", ct, line))
            home = g.get("home")
            sp = ((ctx.get("spread") or {}).get(home) or {}).get("line") if home else None
            if sp is not None:
                out.append((("Spread", game, home), game, home, ct, sp))
    return out


def track(snaps):
    """
    snaps: [(captured_at iso string, kind, snapshot dict)] in any order. Returns {line key: record} where a record has
    market, game, who, commence_time, first/last/high/low line and the time of each (the 'quotes' list is kept in time order).
    """
    recs = {}
    for t, kind, snap in sorted(snaps, key=lambda x: x[0]):
        for key, game, who, ct, line in _quotes(snap, kind):
            r = recs.get(key)
            if r is None:
                recs[key] = {"market": key[0], "game": game, "who": who, "commence_time": ct,
                             "first": line, "first_t": t, "last": line, "last_t": t,
                             "high": line, "high_t": t, "low": line, "low_t": t, "n": 1}
                continue
            r["last"], r["last_t"], r["n"] = line, t, r["n"] + 1
            if line > r["high"]:
                r["high"], r["high_t"] = line, t
            if line < r["low"]:
                r["low"], r["low_t"] = line, t
    return recs


def big_moves(recs, min_move=2.0):
    """The records whose range is at least min_move, with net, range and a plain-words direction; biggest range first."""
    out = []
    for r in recs.values():
        rng = round(r["high"] - r["low"], 1)
        if rng < min_move:
            continue
        net = round(r["last"] - r["first"], 1)
        hrs = None
        try:
            hrs = (datetime.fromisoformat(r["commence_time"].replace("Z", "+00:00"))
                   - datetime.fromisoformat(r["last_t"])).total_seconds() / 3600
        except Exception:  # noqa: BLE001
            pass
        out.append({**r, "net": net, "range": rng, "hours_to_tip": hrs,
                    "direction": "UP" if net > 0 else "DOWN" if net < 0 else "round trip"})
    out.sort(key=lambda r: (-r["range"], r["game"]))
    return out


def load_day(list_dir, load_json, day, stride=3, workers=8):
    """{sport: {line key: record}} for one day. list_dir(path) and load_json(path) read the repo (GitHub or a test double)."""
    files = list_files(list_dir, day)
    jobs = [(sport, kind, path) for sport, kinds in files.items() for kind, lst in kinds.items()
            for _, path in pick_files(lst, stride)]

    def one(job):
        sport, kind, path = job
        try:
            snap = load_json(path)
        except Exception:  # noqa: BLE001
            return sport, kind, None
        return sport, kind, snap

    per = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for sport, kind, snap in ex.map(one, jobs):
            if snap and snap.get("captured_at"):
                per.setdefault(sport, []).append((snap["captured_at"], kind, snap))
    return {sport: track(s) for sport, s in per.items()}
