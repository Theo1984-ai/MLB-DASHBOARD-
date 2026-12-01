import gzip, ssl, urllib.request
H = {"User-Agent": "Mozilla/5.0 (compatible; mlb-dashboard/1.0)", "Accept": "text/markdown, */*", "Accept-Encoding": "gzip"}
for u in ("https://docs.novig.com/public-data/overview.md", "https://docs.novig.com/public-data/trades.md", "https://docs.novig.com/public-data/markets.md"):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=20, context=ssl.create_default_context())
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        print("=====", u, r.status, len(b)); print(b[:3500].decode("utf8", "replace"))
    except Exception as e:  # noqa: BLE001
        print("ERR", u, e)
