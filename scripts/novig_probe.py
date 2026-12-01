"""One-off: can GitHub Actions reach Novig, and is any data public?"""
import gzip, ssl, urllib.request, urllib.error
H = {"User-Agent": "Mozilla/5.0 (compatible; mlb-dashboard/1.0)", "Accept": "*/*", "Accept-Encoding": "gzip"}
for u in ("https://novig.us", "https://www.novig.us", "https://api.novig.us", "https://api.novig.us/v1/markets", "https://docs.novig.us",
          "https://app.novig.us", "https://novig.us/robots.txt", "https://novig.us/api", "https://api.novig.us/docs"):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=20, context=ssl.create_default_context())
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        print("OK ", r.status, u, r.headers.get("Content-Type"), b[:300].decode("utf8", "replace").replace("\n", " "))
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, u, e.read()[:200].decode("utf8", "replace").replace("\n", " "))
    except Exception as e:  # noqa: BLE001
        print("ERR", u, e)
