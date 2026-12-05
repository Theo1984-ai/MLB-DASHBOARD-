"""
Telegram alerts: ONE play type only, the college basketball team-total OVER from Top Plays.

  Rule (scripts.top_plays.alert_matches, Over side only): a BetRivers team-total line 3 or 4 points below Pinnacle's,
  priced -160 to -250. Back-test, Nov 2 to Dec 4: the Overs went 164-68 (71%, +8% ROI); the Unders of the same rule lost,
  so they are not sent. A small sample, so keep stakes small.

Nothing else is sent: the Tier A play alerts and the NHL shots, NBA threes, NHL points and triple Over alerts were all removed at
the user's request. This job reads the NCAAB line alerts (best_plays_log/line_alert_results/NCAAB/<date>.json) and each half hour,
after they are updated, sends every matching Over whose game has not started, once per team and game. A long list goes out as
several messages. It uses the same secrets (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) and the same Automation-page switch as before.
Sent plays are remembered in best_plays_log/filter_alerts/<date>.json so nothing is sent twice.
"""
import os
from datetime import datetime, timedelta

from scripts import best_plays as bp
from scripts import top_plays as tp
from scripts.best_plays_alerts import APP_URL, EASTERN, send_telegram

SENT_SUB = "filter_alerts"
NCAAB_ALERT_SUB = "line_alert_results/NCAAB"
CFG = {
    "min_minutes_to_start": 15,   # not a game that is about to start
    "max_age_hours": 12,          # first seen within this long (no old backlog when switched on)
    "plays_per_message": 15,      # a longer list is sent as several messages (Telegram cuts off text over 4096 characters)
    "quiet_start": 23,            # no alerts from 11 PM ...
    "quiet_end": 8,               # ... until 8 AM ET
}


def _parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def team_key(rec):
    return f"team|{rec['game']}|{rec['who']}|{rec['commence_time'][:10]}"


def pick_ncaab(alerts, sent, now_et, cfg=CFG):
    """
    New NCAAB team-total Overs that pass the Top Plays rule: [(pick id, play)], soonest game first. `alerts` is {pick id: line alert
    record} (best_plays_log/line_alert_results/NCAAB). One alert per team and game (a re-alert at a moved line is skipped).
    """
    if now_et.hour >= cfg["quiet_start"] or now_et.hour < cfg["quiet_end"]:
        return []
    out, teams = [], set()
    for pid, raw in sorted(alerts.items(), key=lambda kv: (kv[1]["commence_time"], kv[1]["first_seen"]["t"])):
        if pid in sent or (raw.get("result") or {}).get("outcome"):
            continue
        rec = tp.alert_to_rec(raw)
        if rec["bet"] != "OVER" or not tp.alert_matches(rec):
            continue
        tkey = team_key(rec)
        if tkey in sent or tkey in teams:
            continue
        tip = _parse(rec["commence_time"])
        if tip - now_et < timedelta(minutes=cfg["min_minutes_to_start"]):
            continue
        if now_et - _parse(rec["first_seen"]["t"]) > timedelta(hours=cfg["max_age_hours"]):
            continue
        teams.add(tkey)
        f = rec["first_seen"]
        out.append((pid, {**rec, "line": f["line"], "price": f["price"], "book": f["book"], "pin_line": f["pin_line"], "gap": f["gap"]}))
    return out


def format_ncaab(picks):
    lines = ["🏀 College basketball team-total Over (Top Plays rule: line 3-4 below Pinnacle, -160 to -250, BetRivers). "
             "Back-test 164-68, +8% ROI, small sample: keep stakes small."]
    for _, p in picks:
        start = _parse(p["commence_time"]).astimezone(EASTERN).strftime("%I:%M %p").lstrip("0")
        lines.append(f"\n🏀 {p['who']}: team total OVER {p['line']} @ {bp.BOOK_DISPLAY.get(p['book'], p['book'])} {p['price']:+d}\n"
                     f"Pinnacle {p['pin_line']:g} (gap {p['gap']:g}) · {p['game']} · {start} ET")
    lines.append(f"\nCheck the price first, the line can move. {APP_URL}")
    return "\n".join(lines)


def run(date, now_et, iso, load, save, inj=None, log_dir="best_plays_log", urlopen=None, list_names=None):
    """
    Send the new matching NCAAB team-total Overs from yesterday's, today's and tomorrow's line alert files. Returns the number sent.
    (inj and list_names are accepted for the caller's sake and not used.) Needs the two Telegram secrets (without them nothing
    happens) and respects the Automation-page switch.
    """
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return 0
    if load("automation_config.json").get("jobs", {}).get("telegram_alerts") is False:
        print("Telegram alerts are switched off on the Automation page.")
        return 0
    path = f"{log_dir}/{SENT_SUB}/{date}.json"
    today_sent = load(path) or {}
    yesterday = (now_et - timedelta(days=1)).strftime("%Y-%m-%d")
    sent = set(today_sent) | set(load(f"{log_dir}/{SENT_SUB}/{yesterday}.json") or {})
    alerts = {}
    for d in (yesterday, date, (now_et + timedelta(days=1)).strftime("%Y-%m-%d")):
        alerts.update(load(f"{log_dir}/{NCAAB_ALERT_SUB}/{d}.json") or {})
    picks = pick_ncaab(alerts, sent, now_et)
    if not picks:
        return 0
    kw = {"urlopen": urlopen} if urlopen else {}
    n, step = 0, CFG["plays_per_message"]
    for i in range(0, len(picks), step):
        chunk = picks[i:i + step]
        if not send_telegram(token, chat, format_ncaab(chunk), **kw):
            break                                   # the rest is tried again on the next run
        for pid, p in chunk:
            today_sent[pid] = iso
            today_sent[team_key(p)] = iso
        n += len(chunk)
    if n:
        save(path, today_sent, f"Telegram NCAAB Over alerts {date}: {n} sent")
    return n
