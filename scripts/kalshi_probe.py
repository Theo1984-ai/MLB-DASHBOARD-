"""One-off probe of Kalshi's public API (reachable from GitHub Actions, not the sandbox): lists sports series, a sample game event with
markets, and a sample trades page, so the Market Flow parser can be written from real data."""
import gzip, json, ssl, sys, urllib.request

BASE = "https://api.elections.kalshi.com/trade-api/v2"
H = {"User-Agent": "Mozilla/5.0 (compatible; mlb-dashboard/1.0)", "Accept": "application/json", "Accept-Encoding": "gzip"}


def get(path):
    req = urllib.request.Request(BASE + path, headers=H)
    try:
        r = urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context())
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        return json.loads(b)
    except Exception as e:  # noqa: BLE001
        print("ERR", path, e)
        return None


def show(x, n=1500):
    print(json.dumps(x, indent=1)[:n])


s = get("/series?category=Sports") or {}
ser = s.get("series") or []
print("sports series:", len(ser))
for x in ser:
    t = x.get("ticker", "")
    if any(k in t for k in ("NFL", "NBA", "NHL", "NCAA", "CFB", "CBB", "MLB")):
        print(" ", t, "|", x.get("title"))
for st in ("KXNBAGAME", "KXNFLGAME", "KXNHLGAME", "KXNCAAFGAME", "KXNCAAMBGAME"):
    e = get(f"/events?series_ticker={st}&status=open&with_nested_markets=true&limit=3")
    evs = (e or {}).get("events") or []
    print("\n==", st, "events:", len(evs))
    if evs:
        show(evs[0], 2500)
        mk = (evs[0].get("markets") or [{}])[0]
        if mk.get("ticker"):
            tr = get(f"/markets/trades?ticker={mk['ticker']}&limit=5")
            print("-- trades"); show(tr, 1200)
        break

print("\n\n#### EVENT/MARKET FIELDS")
for st in ("KXNBAGAME", "KXNHLGAME", "KXNFLGAME", "KXNCAAMBGAME"):
    e = get(f"/events?series_ticker={st}&status=open&with_nested_markets=true&limit=2")
    for ev in (e or {}).get("events") or []:
        print(st, {k: v for k, v in ev.items() if k != "markets"})
        mk = (ev.get("markets") or [{}])[0]
        print("   market:", {k: mk.get(k) for k in ("ticker", "occurrence_datetime", "expected_expiration_time", "close_time", "open_time", "yes_sub_title", "no_sub_title", "status", "result", "volume_fp")})
        break
print("\n#### SETTLED SAMPLE")
e = get("/events?series_ticker=KXNBAGAME&status=settled&with_nested_markets=true&limit=1")
for ev in (e or {}).get("events") or []:
    for m in ev.get("markets") or []:
        print({k: m.get(k) for k in ("ticker", "status", "result", "yes_sub_title", "settlement_value_dollars", "expiration_value")})
r = get("/markets/trades?ticker=KXNBAGAME-26DEC01INDCLE-IND&limit=1000")
print("trades page size:", len((r or {}).get("trades") or []), "cursor:", bool((r or {}).get("cursor")))
