"""One-off: does Circa return NHL player props through our odds provider?"""
import json, os, urllib.request, collections
key = os.environ["ODDS_API_KEY"]
B = "https://api.the-odds-api.com/v4/sports/icehockey_nhl"
def get(u):
    r = urllib.request.urlopen(u.replace("KEY", key), timeout=30)
    return json.loads(r.read())
events = get(f"{B}/events?apiKey=KEY")
print("NHL events:", len(events))
markets = "player_points,player_goals,player_assists,player_shots_on_goal,player_power_play_points,player_total_saves"
tot = collections.Counter(); circa = collections.Counter(); pin = collections.Counter()
sample = []
for ev in events[:8]:
    try:
        d = get(f"{B}/events/{ev['id']}/odds?apiKey=KEY&bookmakers=circasports,pinnacle&markets={markets}&oddsFormat=american")
    except Exception as e:  # noqa: BLE001
        print("ERR", ev.get("home_team"), str(e).replace(key, "***")); continue
    for b in d.get("bookmakers", []):
        for m in b.get("markets", []):
            n = len(m.get("outcomes", []))
            if b["key"] == "circasports":
                circa[m["key"]] += n
                if len(sample) < 4 and m["outcomes"]: sample.append((ev["home_team"], m["key"], m["outcomes"][:2]))
            if b["key"] == "pinnacle": pin[m["key"]] += n
            tot[b["key"]] += n
print("props outcomes by book (first 8 games):")
for k, n in tot.most_common(25): print("   ", k, n)
print("CIRCA by market:", dict(circa)); print("PINNACLE by market:", dict(pin))
for s in sample: print("sample:", json.dumps(s)[:300])
