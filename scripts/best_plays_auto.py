"""
Headless version of the Best Plays 📸 button, for the scheduled GitHub Action.

Snapshots every sport with a game today, saves the snapshot files, logs the picks and game
predictions, and grades anything that finished. Same logic and same files as the page.
Needs THE_ODDS_API_KEY and GITHUB_TOKEN in the environment.
"""
import importlib.util
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from scripts import best_plays as bp  # noqa: E402
from scripts import best_plays_alerts as alerts  # noqa: E402
from scripts import injuries as injm  # noqa: E402
from scripts import first_seen as fs  # noqa: E402
from scripts import clv as clvm  # noqa: E402
from scripts import filter_alerts as falerts  # noqa: E402
from scripts import prop_signals as psig  # noqa: E402
from scripts import td_props as tdp  # noqa: E402
from scripts import goal_tracker as gtr  # noqa: E402
from scripts import nhl_shooting as shoot  # noqa: E402
from scripts import nba_box as nbabox  # noqa: E402
from scripts import line_alert_results as lar  # noqa: E402
from scripts import market_flow as mflow  # noqa: E402
from scripts import market_flow_tracker as mtrack  # noqa: E402
from scripts import kalshi_flow as kflow  # noqa: E402

# Load github_storage straight from its file: importing the `data` package would pull in
# pandas and the rest of the app, which the Actions runner doesn't install.
_spec = importlib.util.spec_from_file_location("github_storage", os.path.join(ROOT, "data", "github_storage.py"))
gh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gh)

EASTERN = ZoneInfo("America/New_York")
OWNER, REPO = "Theo1984-ai", "MLB-DASHBOARD-"
LOG_DIR = "best_plays_log"
LOOSE_TH = {"min_edge": -1.0, "min_stale": 1, "min_gap": 0.5, "max_juice": 1000}
MIN_GAP_MINUTES = 25   # the workflow wakes every 10 minutes (the outside timer every 15); a wake-up is skipped if a run started this recently. 25 gives a snapshot about every 30 minutes (every 45 before)
ODDS_KEY = os.environ.get("THE_ODDS_API_KEY", "")
TOKEN = os.environ.get("GITHUB_TOKEN", "")


def load(path):
    return gh.load_json(TOKEN, OWNER, REPO, path) or {}


def first_totals(date, sport):
    """Earliest non-empty saved totals snapshot of the day for a sport."""
    folder = f"{LOG_DIR}/snapshots/{date}"
    names = sorted(i["name"] for i in gh.list_dir(TOKEN, OWNER, REPO, folder)
                   if re.fullmatch(rf"{sport}_\d{{4}}_totals\.json", i["name"]))
    for name in names:
        snap = gh.load_json(TOKEN, OWNER, REPO, f"{folder}/{name}")
        if (snap or {}).get("games"):
            return snap
    return None


def grade_recent(now_et, days=7):
    for sub, grader, label in (("picks", bp.grade_log, "picks"),
                               (fs.LOG_SUB, bp.grade_log, "first-seen splits"),
                               (psig.LOG_SUB, bp.grade_log, "prop signals"),
                               (tdp.LOG_SUB, bp.grade_log, "TD props"),
                               (gtr.LOG_SUB, bp.grade_log, "goal tracker"),
                               ("claude_picks", bp.grade_log, "Claude picks"),
                               ("predictions", bp.grade_predictions, "predictions")):
        have = {i["name"] for i in gh.list_dir(TOKEN, OWNER, REPO, f"{LOG_DIR}/{sub}")}
        for i in range(days):
            d = (now_et - timedelta(days=i)).strftime("%Y-%m-%d")
            if f"{d}.json" not in have:
                continue
            path = f"{LOG_DIR}/{sub}/{d}.json"
            log = load(path)
            # Player results are posted as soon as ESPN marks the game final (the grader only settles a
            # pick once the game is completed), so don't wait the old 4 hours after the start.
            c = grader(log, now_et, finished_after_hours=1.5) if grader is bp.grade_log else grader(log, now_et)
            for e in c["errors"][:2]:
                print(f"grading {label} {d}: {e}")
            if c["graded"] or c.get("no_data"):
                gh.save_json(TOKEN, OWNER, REPO, path, log, commit_msg=f"{label} {d}: graded {c['graded']}")
                print(f"graded {c['graded']} {label} for {d}")


LINE_ALERT_DAYS = {"NHL": 14}      # how many days back to grade (NHL was backfilled further); the others a few days


def grade_line_alerts(now_et, errors, days=None):
    """Settle the line alert plays (team totals) from ESPN final scores and keep the results on GitHub."""
    for sport, hist_dir in lar.SPORTS.items():
        days_back = days or LINE_ALERT_DAYS.get(sport, 4)
        have = {i["name"] for i in gh.list_dir(TOKEN, OWNER, REPO, hist_dir)}
        have |= {i["name"] for i in gh.list_dir(TOKEN, OWNER, REPO, f"{lar.HOURLY_DIR}/{sport}")}
        for i in range(days_back):
            day = (now_et - timedelta(days=i)).strftime("%Y-%m-%d")
            if f"{day}.json" not in have:
                continue
            path = f"{lar.RESULTS_DIR}/{sport}/{day}.json"
            try:
                results = load(path)
                history = bp.merge_line_alert_history(load(f"{hist_dir}/{day}.json"),
                                                      load(f"{lar.HOURLY_DIR}/{sport}/{day}.json"))
                added, graded, errs = lar.grade_day(day, sport, history, results, now_et)
                errors.extend(f"{sport} line alert grading {day}: {e}" for e in errs[:1])
                if added or graded:
                    gh.save_json(TOKEN, OWNER, REPO, path, results,
                                 commit_msg=f"{sport} line alert results {day}: {added} new, {graded} graded")
                    print(f"{sport} line alert {day}: {added} new plays, {graded} graded")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sport} line alert results {day}: {e}")


def minutes_since_last_run(now_et):
    """Minutes since the last successful scheduled snapshot (heartbeat file), or None if there is none."""
    t = load(f"{LOG_DIR}/last_run.json").get("t")
    try:
        return (now_et - datetime.fromisoformat(t)).total_seconds() / 60
    except Exception:  # noqa: BLE001
        return None


def send_alerts(plays, log, date, now_et, iso, inj=None):
    """Telegram the best new plays once (needs the two secrets; the Automation page can switch it off)."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    if load("automation_config.json").get("jobs", {}).get("telegram_alerts") is False:
        print("Telegram alerts are switched off on the Automation page.")
        return
    picks = alerts.pick_alerts(plays, log, date, now_et, inj=inj)
    if picks and alerts.send_telegram(token, chat, alerts.format_alert(picks, inj)):
        for pid, _ in picks:
            log[pid]["alerted"] = iso
        print(f"Telegram: sent {len(picks)} alert(s)")


def refresh_injuries(date, errors):
    """Fetch ESPN injuries and lineups for every sport and save them (only when changed).
    Returns {sport: {"teams": ...}} for the alerts; a sport that fails keeps its last saved copy."""
    out = {}
    for sport in injm.PATHS:
        path = f"{LOG_DIR}/injuries/{sport}.json"
        try:
            old = load(path)
            new = {"teams": injm.fetch_injuries(sport), "lineups": injm.fetch_lineups(sport, date), "date": date}
            out[sport] = new
            if {k: old.get(k) for k in new} != new:
                new["fetched"] = datetime.now(tz=EASTERN).isoformat()
                gh.save_json(TOKEN, OWNER, REPO, path, new, commit_msg=f"Injuries {sport}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sport} injuries: {e}")
            try:
                out[sport] = load(path)
            except Exception:  # noqa: BLE001
                pass
    return out


def _snapshot_names(folder):
    return [i["name"] for i in gh.list_dir(TOKEN, OWNER, REPO, folder)]


def _save_json(path, data, msg):
    gh.save_json(TOKEN, OWNER, REPO, path, data, commit_msg=msg)


EARLY_SPORTS = ("NFL", "CFB")
EARLY_FROM_HOUR = 7            # the day's early look runs on the first wake-up at or after 7 AM ET


def early_snapshot(now_et, iso, errors, snap=None):
    """Once a day, look at NFL and college football games on the next few days (props only) and log the first
    time each game's line splits show up, under that game's own date. Returns the number logged, or None
    when it was skipped. `snap` replaces the Odds API call in tests."""
    today = now_et.strftime("%Y-%m-%d")
    if now_et.hour < EARLY_FROM_HOUR or load(f"{LOG_DIR}/early_run.json").get("date") == today:
        return None
    snap = snap or (lambda sport: bp.snapshot_upcoming_props(ODDS_KEY, sport, now_et)[0])
    logs, total, ok = {}, 0, True
    for sport in EARLY_SPORTS:
        try:
            s = snap(sport)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sport} early look: {e}")
            ok = False
            continue
        errors.extend(s.get("errors", [])[:3])
        by_day = {}
        for p in fs.split_plays(sport, s, now_et):
            by_day.setdefault(fs.game_date(p), []).append(p)
        for day, plays in by_day.items():
            if day not in logs:
                logs[day] = load(f"{LOG_DIR}/{fs.LOG_SUB}/{day}.json")
            total += fs.update_log(logs[day], plays, iso, day)
        print(f"{sport} early look: {len(s['games'])} upcoming games with props")
    for day, log in logs.items():
        gh.save_json(TOKEN, OWNER, REPO, f"{LOG_DIR}/{fs.LOG_SUB}/{day}.json", log,
                     commit_msg=f"First-seen splits {day}: early look")
    if ok:
        gh.save_json(TOKEN, OWNER, REPO, f"{LOG_DIR}/early_run.json", {"date": today},
                     commit_msg=f"Early look done {today}")
    return total


def is_manual():
    """A hand-started run. The outside timer starts runs the same way but sends source=timer, which
    should behave like a scheduled run (respect the on/off switch and the minimum gap between runs)."""
    return (os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.environ.get("RUN_SOURCE", "").strip().lower() != "timer")


def telegram_test():
    """One test message, no Odds API calls. Started from the workflow's 'send_test_message' input."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        sys.exit("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are not both set as repo secrets.")
    if not alerts.send_telegram(token, chat, "✅ Test message from your Best Plays auto snapshot. "
                                "Telegram alerts are connected."):
        sys.exit("Telegram did not accept the message. Check the token and chat ID secrets, "
                 "and that you have sent your bot a message first.")
    print("Telegram test message sent.")


def main():
    if os.environ.get("TELEGRAM_TEST") == "true":
        telegram_test()
        return
    if not (ODDS_KEY and TOKEN):
        sys.exit("THE_ODDS_API_KEY and GITHUB_TOKEN are required")
    # The page's toggle (best_plays_log/auto_config.json). A manual "Run workflow" ignores it.
    if not is_manual() and \
            load(f"{LOG_DIR}/auto_config.json").get("enabled", True) is False:
        print("Auto snapshot is switched off on the Best Plays page. Nothing to do.")
        return
    now_et = datetime.now(tz=EASTERN)
    date, hhmm, iso = now_et.strftime("%Y-%m-%d"), now_et.strftime("%H%M"), now_et.isoformat()
    # GitHub starts scheduled runs late or skips some, so the workflow is scheduled every 10 minutes and
    # each wake-up only does the work when the last good run is old enough. That keeps it about every 30 minutes
    # but lets the next wake-up catch up after a skipped slot. A manual "Run workflow" always runs.
    if not is_manual():
        ago = minutes_since_last_run(now_et)
        if ago is not None and ago < MIN_GAP_MINUTES:
            print(f"Last snapshot finished {ago:.0f} minutes ago (under {MIN_GAP_MINUTES}); skipping this wake-up.")
            return
    plays, pred_rows, snaps, errors, failed = [], [], {}, [], []
    for sport in bp.SPORTS:
        try:
            res, quota = bp.snapshot_sport(ODDS_KEY, sport, now_et)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sport}: {e}")
            failed.append(sport)
            continue
        print(f"{sport}: {'no games' if not res else str(res['n_games']) + ' games'} (quota left {quota})")
        if not res:
            continue
        snaps[sport] = res
        errors += res["errors"]
        roster_cache = {}
        try:
            teams = {t for g in res["tt_snap"]["games"] + res["props_snap"]["games"] for t in (g["away"], g["home"])}
            path = f"{LOG_DIR}/rosters/{sport}.json"
            roster_cache = load(path)
            roster_cache, r_errs, changed = bp.espn_rosters(sport, teams, roster_cache)
            errors += r_errs[:5]                 # shown in the run log so a team that never gets a roster is visible
            if changed:
                gh.save_json(TOKEN, OWNER, REPO, path, roster_cache, commit_msg=f"Roster cache {sport}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sport} rosters: {e}")
        try:
            first_tt = first_totals(date, sport)
        except Exception:  # noqa: BLE001
            first_tt = None
        first_tt = first_tt or res["tt_snap"]
        roster = bp.roster_lookup(roster_cache)
        plays += bp.annotate(bp.find_plays(sport, res["props_snap"], res["tt_snap"], bp.DEFAULT_TH), sport,
                             res["tt_snap"], first_tt, res["game_snap"], roster)
        loose = bp.annotate(bp.find_plays(sport, res["props_snap"], res["tt_snap"], LOOSE_TH), sport,
                            res["tt_snap"], first_tt, res["game_snap"], roster)
        rows = bp.build_game_rows(sport, res["tt_snap"], first_tt, res["game_snap"], res["props_snap"], loose, now_et)
        if sport in lar.SPORTS:
            try:
                # The scheduled line alert workflows run late and only a few times a day, so the hourly job also
                # detects line alert plays from its own team totals snapshot and saves them next to it.
                hpath = f"{lar.HOURLY_DIR}/{sport}/{date}.json"
                hourly = load(hpath)
                if lar.record_hourly(hourly, lar.hourly_plays(res["tt_snap"], now_et, sport), now_et):
                    gh.save_json(TOKEN, OWNER, REPO, hpath, hourly,
                                 commit_msg=f"{sport} line alert (hourly) {date} {hhmm}")
                bp.attach_line_alerts(rows, bp.line_alert_signals(bp.merge_line_alert_history(
                    load(f"{lar.SPORTS[sport]}/{date}.json"), hourly)))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sport} line alert signals: {e}")
        pred_rows += bp.predict_rows(sport, rows)
    plays.sort(key=lambda p: -p["adj"])
    inj = refresh_injuries(date, errors)
    try:
        n_early = early_snapshot(now_et, iso, errors)
        if n_early is not None:
            print(f"early look: {n_early} new line splits for upcoming NFL/CFB games")
    except Exception as e:  # noqa: BLE001
        errors.append(f"early look: {e}")

    if snaps:
        for sport, res in snaps.items():
            for kind, snap in (("props", res["props_snap"]), ("totals", res["tt_snap"]), ("game", res["game_snap"])):
                gh.save_json(TOKEN, OWNER, REPO, f"{LOG_DIR}/snapshots/{date}/{sport}_{hhmm}_{kind}.json", snap,
                             commit_msg=f"Best plays snapshot {sport} {kind} {date} {hhmm}")
        log = load(f"{LOG_DIR}/picks/{date}.json")
        new = bp.update_log(log, plays, iso, date)
        checked = sum(bp.add_checks(log, r["props_snap"], r["tt_snap"], iso) for r in snaps.values())
        send_alerts(plays, log, date, now_et, iso, inj)
        gh.save_json(TOKEN, OWNER, REPO, f"{LOG_DIR}/picks/{date}.json", log,
                     commit_msg=f"Best plays log {date}: {new} new picks, {checked} checks")
        try:
            # Every saved props snapshot not logged yet (this run's, plus any taken by hand) gets its first sightings
            # recorded at the time it was taken.
            n_fs = sum(fs.catch_up(d, _snapshot_names, load, _save_json)
                       for d in (date, (now_et - timedelta(days=1)).strftime("%Y-%m-%d")))
            print(f"first-seen: {n_fs} new line splits")
        except Exception as e:  # noqa: BLE001
            errors.append(f"first-seen: {e}")
        try:
            # Telegram: NHL shots Over (2+ books stale) and NBA threes Over, each play once.
            n_fa = falerts.run(date, now_et, iso, load, _save_json, inj, list_names=_snapshot_names)
            if n_fa:
                print(f"Telegram: sent {n_fa} NHL shots / NBA threes play(s)")
        except Exception as e:  # noqa: BLE001
            errors.append(f"filter alerts: {e}")
        try:
            # Closing line (Pinnacle's last line before tip-off) of every First Seen play whose game has started.
            n_clv = sum(clvm.catch_up(d, now_et, _snapshot_names, load, _save_json)
                        for d in (date, (now_et - timedelta(days=1)).strftime("%Y-%m-%d")))
            print(f"CLV: {n_clv} closing lines")
        except Exception as e:  # noqa: BLE001
            errors.append(f"CLV: {e}")
        try:
            # Market Flow (Polymarket trades): about every 30 minutes, a report for each sport, then record the playable sides and
            # grade the finished games. This job wakes reliably; the separate Market flow workflow's own timer did not.
            res = mflow.run_scheduled(
                now_et, iso, load, _save_json,
                track=lambda reps: mtrack.track(reps, load, _save_json, now_et.astimezone(timezone.utc)))
            if res is not None:
                print(f"Market flow: {res}")
                # Kalshi too, in its own folders, right after each Polymarket run (same timing).
                kres = kflow.run_after(
                    now_et, load, _save_json,
                    lambda reps, fetch, sub: mtrack.track(reps, load, _save_json, now_et.astimezone(timezone.utc), fetch=fetch, sub=sub))
                print(f"Kalshi flow: {kres}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"market flow: {e}")
        try:
            n_ps = sum(psig.catch_up(d, _snapshot_names, load, _save_json)
                       for d in (date, (now_et - timedelta(days=1)).strftime("%Y-%m-%d")))
            print(f"prop signals: {n_ps} new")
        except Exception as e:  # noqa: BLE001
            errors.append(f"prop signals: {e}")
        try:
            n_td = sum(tdp.catch_up(d, _snapshot_names, load, _save_json)
                       for d in (date, (now_et - timedelta(days=1)).strftime("%Y-%m-%d")))
            print(f"TD props: {n_td} new")
        except Exception as e:  # noqa: BLE001
            errors.append(f"TD props: {e}")
        try:
            # Box scores of finished NHL games (shots and goals), then the goals tracker that uses them.
            n_box = shoot.harvest_recent(now_et, load, _save_json)
            n_gt = sum(gtr.catch_up(d, _snapshot_names, load, _save_json)
                       for d in (date, (now_et - timedelta(days=1)).strftime("%Y-%m-%d")))
            print(f"NHL shooting: {n_box} new box scores; goal tracker: {n_gt} new")
        except Exception as e:  # noqa: BLE001
            errors.append(f"goal tracker: {e}")
        try:
            # Box scores of finished NBA games (minutes, threes made and attempted per player).
            n_nba = nbabox.harvest_recent(now_et, load, _save_json)
            if n_nba:
                print(f"NBA box scores: {n_nba} new games")
        except Exception as e:  # noqa: BLE001
            errors.append(f"NBA box scores: {e}")
        plog = load(f"{LOG_DIR}/predictions/{date}.json")
        n_pred = bp.update_predictions(plog, pred_rows, iso, date)
        gh.save_json(TOKEN, OWNER, REPO, f"{LOG_DIR}/predictions/{date}.json", plog,
                     commit_msg=f"Game predictions {date}: {n_pred} new, {len(pred_rows)} updated")
        print(f"saved: {new} new picks, {checked} checks, {n_pred} new predictions")
    try:
        grade_recent(now_et)
    except Exception as e:  # noqa: BLE001
        errors.append(f"grading: {e}")
    try:
        grade_line_alerts(now_et, errors)
    except Exception as e:  # noqa: BLE001
        errors.append(f"line alert grading: {e}")
    for e in errors:
        print("note:", e)
    if not failed:
        gh.save_json(TOKEN, OWNER, REPO, f"{LOG_DIR}/last_run.json", {"t": iso},
                     commit_msg=f"Auto snapshot heartbeat {hhmm}")
    if failed:
        # Show the run red in GitHub (e.g. a bad Odds API key gives 401 for every sport), after saving what we could.
        sys.exit(f"Snapshot failed for: {', '.join(failed)}")


if __name__ == "__main__":
    main()
