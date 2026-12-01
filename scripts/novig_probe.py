import gzip, ssl, urllib.request, urllib.error
H = {"User-Agent": "Mozilla/5.0 (compatible; mlb-dashboard/1.0)", "Accept": "text/markdown, */*", "Accept-Encoding": "gzip"}
for u in ("https://docs.novig.us/index.md", "https://docs.novig.us/llms.txt"):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=20, context=ssl.create_default_context())
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        print("=====", u, r.status, len(b)); print(b[:6000].decode("utf8", "replace"))
    except Exception as e:  # noqa: BLE001
        print("ERR", u, e)
