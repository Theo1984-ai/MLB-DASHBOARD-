"""One-off: which bookmakers does our odds provider return across all regions?"""
import json, os, urllib.request, collections
key = os.environ["ODDS_API_KEY"]
for sport in ("basketball_nba", "icehockey_nhl", "americanfootball_nfl"):
    url = (f"https://api.the-odds-api.com/v4/sports/{sport}/odds?apiKey={key}&regions=us,us2,eu,uk,au,us_ex&markets=h2h&oddsFormat=american")
    try:
        r = urllib.request.urlopen(url, timeout=30)
        data = json.loads(r.read())
        c = collections.Counter()
        for g in data:
            for b in g.get("bookmakers", []):
                c[(b["key"], b["title"])] += 1
        print(sport, "games:", len(data), "| quota remaining:", r.headers.get("x-requests-remaining"))
        for (k, t), n in sorted(c.items()):
            print("   ", k, "|", t, "|", n)
    except Exception as e:  # noqa: BLE001
        print(sport, "ERR", str(e).replace(key, "***"))
