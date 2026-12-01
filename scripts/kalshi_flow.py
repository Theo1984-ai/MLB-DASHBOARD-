"""
Market flow from Kalshi (a US-regulated exchange): the same cash % / orders % / delta view as scripts.market_flow, for each game's
winner market. Kalshi trades are anonymous, so there is no top-wallet share (the playable check skips it when it is unknown).

Each game is an event with two markets, one per team ("<team> wins", yes = that team wins). A trade on a market is a bet:
  taker yes  -> a bet on that market's team, cost = contracts x yes price
  taker no   -> a bet on the other team,     cost = contracts x no price
Reports are saved to best_plays_log/kalshi_flow/<date>/<SPORT>_latest.json and the playable sides to kalshi_flow_plays/<date>.json,
kept apart from Polymarket's so the two records are never mixed. Kalshi is reachable from GitHub Actions, not from the cloud sandbox.

    python -m scripts.kalshi_flow [NFL | NBA | NHL | CFB | NCAAB | MLB | ALL]
"""
import gzip
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from scripts import market_flow as mf

BASE = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = {"NFL": "KXNFLGAME", "NBA": "KXNBAGAME", "NHL": "KXNHLGAME", "CFB": "KXNCAAFGAME", "NCAAB": "KXNCAAMBGAME", "MLB": "KXMLBGAME"}
ALL_SPORTS = ("NFL", "NBA", "NHL", "CFB", "NCAAB", "MLB")
REPORT_SUB = "kalshi_flow"
PLAYS_SUB = "kalshi_flow_plays"
START_OFFSET_H = 3        # a market's occurrence time is about 3 hours after the start (checked on NBA and NFL), so start = it minus 3 h
MAX_GAMES = 25
MAX_TRADES = 5000
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; mlb-dashboard/1.0)", "Accept": "application/json", "Accept-Encoding": "gzip"}
_CTX = ssl.create_default_context()
_PAUSE = 0.12             # seconds between calls, to stay under the public rate limit


def _get(path):
    """The decoded JSON of a Kalshi API path, retrying once after a 429. Raises on other failures."""
    for attempt in (0, 1):
        time.sleep(_PAUSE)
        req = urllib.request.Request(BASE + path, headers=_HEADERS)
        try:
            resp = urllib.request.urlopen(req, timeout=30, context=_CTX)
            body = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return json.loads(body)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                time.sleep(2)
                continue
            raise
    return None


def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _when(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def fetch_events(series):
    """Open game events of a series, with their markets: [event]."""
    out, cursor = [], ""
    for _ in range(5):
        r = _get(f"/events?series_ticker={series}&status=open&with_nested_markets=true&limit=200"
                 + (f"&cursor={cursor}" if cursor else "")) or {}
        out += r.get("events") or []
        cursor = r.get("cursor") or ""
        if not cursor:
            break
    return out


def fetch_trades(ticker, max_trades=MAX_TRADES):
    """Newest-first trades of one market (up to max_trades)."""
    out, cursor = [], ""
    while len(out) < max_trades:
        r = _get(f"/markets/trades?ticker={ticker}&limit=1000" + (f"&cursor={cursor}" if cursor else "")) or {}
        rows = r.get("trades") or []
        out += rows
        cursor = r.get("cursor") or ""
        if not rows or not cursor:
            break
    return out[:max_trades]


def event_start(event):
    """Estimated start of a game event (occurrence time minus START_OFFSET_H), or None."""
    for m in event.get("markets") or []:
        d = _when(m.get("occurrence_datetime"))
        if d:
            return d - timedelta(hours=START_OFFSET_H)
    return None


def pick_games(events, now=None, ahead_hours=36, behind_hours=4, limit=MAX_GAMES):
    """Two-team game events starting within the window (soonest first), at most `limit`."""
    now = now or datetime.now(timezone.utc)
    keep = []
    for ev in events:
        mk = [m for m in ev.get("markets") or [] if m.get("status") in (None, "active")]
        if len(mk) != 2:
            continue
        st = event_start(ev)
        if st and now - timedelta(hours=behind_hours) <= st <= now + timedelta(hours=ahead_hours):
            keep.append((st, ev))
    keep.sort(key=lambda x: x[0])
    return [ev for _, ev in keep[:limit]]


def side_stats(trades_by_ticker, markets):
    """
    Side stats for a two-market game. trades_by_ticker = {ticker: [trade]}, markets = the two market dicts. Returns the two sides as in
    scripts.market_flow.side_stats (+ "ticker", the team's own market): [{name, ticker, cash, orders, cash_pct, orders_pct, delta, avg,
    top_wallet_pct (None: anonymous), odds}].
    """
    names = [m.get("yes_sub_title") or m.get("ticker") for m in markets]
    tickers = [m["ticker"] for m in markets]
    cash, orders = [0.0, 0.0], [0, 0]
    for i, tk in enumerate(tickers):
        for t in trades_by_ticker.get(tk) or []:
            n = _f(t.get("count_fp"))
            if n <= 0:
                continue
            if (t.get("taker_outcome_side") or t.get("taker_side")) == "no":
                j, price = 1 - i, _f(t.get("no_price_dollars"))
            else:
                j, price = i, _f(t.get("yes_price_dollars"))
            cash[j] += n * price
            orders[j] += 1
    tc, to = sum(cash), sum(orders)
    out = []
    for i, m in enumerate(markets):
        c, n = cash[i], orders[i]
        cp = 100 * c / tc if tc else 0.0
        op = 100 * n / to if to else 0.0
        price = _f(m.get("last_price_dollars")) or (_f(m.get("yes_bid_dollars")) + _f(m.get("yes_ask_dollars"))) / 2
        out.append({"name": names[i], "ticker": tickers[i], "cash": round(c, 2), "orders": n, "cash_pct": round(cp, 1),
                    "orders_pct": round(op, 1), "delta": round(cp - op, 1), "avg": round(c / n, 2) if n else 0.0,
                    "top_wallet_pct": None, "odds": mf.american(price)})
    return out


def summarize_game(markets, trades_by_ticker):
    sides = side_stats(trades_by_ticker, markets)
    return {"kind": "Moneyline", "question": "Winner", "condition_id": None, "volume": round(sum(s["cash"] for s in sides), 2),
            "trades": sum(s["orders"] for s in sides), "sides": sides}


def collect(sport):
    """One sport's report {captured_at, sport, games, meta} from Kalshi, or None when there are no games with trades."""
    series = SERIES[sport]
    events = fetch_events(series)
    picked = pick_games(events)
    print(f"{sport} (Kalshi {series}): {len(events)} open events, reading {len(picked)} starting within the window")
    games, meta = {}, {}
    for ev in picked:
        mk = [m for m in ev["markets"] if m.get("status") in (None, "active")]
        trades = {}
        for m in mk:
            try:
                trades[m["ticker"]] = fetch_trades(m["ticker"])
            except Exception as e:  # noqa: BLE001
                print(f"  {ev.get('title')}: trades failed for {m['ticker']}: {e}")
        s = summarize_game(mk, trades)
        if not s["trades"]:
            continue
        title = ev.get("title") or ev["event_ticker"]
        games[title] = [s]
        st = event_start(ev)
        meta[title] = {"start": st.isoformat() if st else None, "slug": ev["event_ticker"]}
        h = mf.heaviest([s])
        print(f"  {title}: ${s['volume']:,.0f}, {s['trades']} trades" + (f" | heaviest {h[1]} Δ{h[2]:+.1f}" if h else ""))
    if not games:
        print(f"{sport}: no games with trades")
        return None
    return {"captured_at": datetime.now(mf.EASTERN).isoformat(), "sport": sport, "games": games, "meta": meta}


def report_path(day, sport, root="best_plays_log"):
    return f"{root}/{REPORT_SUB}/{day}/{sport}_latest.json"


def collect_all(sports=ALL_SPORTS):
    out = {}
    for sp in sports:
        try:
            rep = collect(sp)
        except Exception as e:  # noqa: BLE001
            print(f"Kalshi {sp} failed: {e}")
            rep = None
        if rep:
            out[sp] = rep
    return out


def fetch_event(ticker):
    """A Kalshi game event shaped like a Polymarket Gamma event, so the tracker can grade it: its markets carry conditionId = the
    team's market ticker, outcomes [team, "Other"] and outcomePrices [1,0] / [0,1] once the market has a result."""
    r = _get(f"/events/{ticker}?with_nested_markets=true") or {}
    markets = []
    for m in (r.get("event") or {}).get("markets") or []:
        res = m.get("result")
        prices = ["1", "0"] if res == "yes" else ["0", "1"] if res == "no" else ["0", "0"]
        markets.append({"conditionId": m.get("ticker"), "outcomes": json.dumps([m.get("yes_sub_title"), "Other"]),
                        "outcomePrices": json.dumps(prices), "closed": res in ("yes", "no")})
    return {"markets": markets} if markets else None


def run_after(now_et, load, save, track_fn):
    """The Kalshi half of the scheduled run (called right after the Polymarket one): collect every sport, save the reports, then
    track_fn(reports, fetch, sub). Returns {sport: games}."""
    reports = collect_all()
    day = now_et.strftime("%Y-%m-%d")
    for sp, rep in reports.items():
        save(report_path(day, sp), rep, f"Kalshi flow {sp} {day}: {len(rep['games'])} games")
    if reports:
        track_fn(reports, fetch_event, PLAYS_SUB)
    return {sp: len(rep["games"]) for sp, rep in reports.items()}


def run_local(sports=ALL_SPORTS):
    """Hand run: collect and save the reports to local files."""
    out = collect_all(sports)
    for sp, rep in out.items():
        day = datetime.fromisoformat(rep["captured_at"]).astimezone(mf.EASTERN).strftime("%Y-%m-%d")
        path = report_path(day, sp)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(rep, f)
    return out


if __name__ == "__main__":
    arg = (sys.argv[1] if len(sys.argv) > 1 else "ALL").upper()
    run_local(ALL_SPORTS if arg == "ALL" else (arg,))
