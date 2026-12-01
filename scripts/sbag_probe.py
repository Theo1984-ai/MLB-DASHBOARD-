"""One-off reachability check (status and page title only)."""
import gzip, re, ssl, urllib.request, urllib.error
H = {"User-Agent": "Mozilla/5.0 (compatible; mlb-dashboard/1.0)", "Accept": "text/html,*/*", "Accept-Encoding": "gzip"}
for u in ("https://www.sportsbook.ag", "https://sportsbook.ag", "https://www.sportsbetting.ag", "https://www.sportsbook.ag/sbk/sportsbook4/nhl-betting/nhl-props.sbk"):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=20, context=ssl.create_default_context())
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        t = re.search(rb"<title>(.*?)</title>", b, re.S)
        print("OK ", r.status, u, "->", r.geturl(), len(b), "bytes | title:", (t.group(1)[:120].decode("utf8", "replace").strip() if t else None))
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, u, e.read()[:150].decode("utf8", "replace").replace("\n", " "))
    except Exception as e:  # noqa: BLE001
        print("ERR", u, e)
