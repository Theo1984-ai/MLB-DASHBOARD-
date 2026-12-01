"""One-off: read the public landing page of a site and list what it loads (no login, no private endpoints)."""
import gzip, re, ssl, urllib.request
H = {"User-Agent": "Mozilla/5.0 (compatible; mlb-dashboard/1.0)", "Accept": "text/html,*/*", "Accept-Encoding": "gzip"}
r = urllib.request.urlopen(urllib.request.Request("https://luckysp.com", headers=H), timeout=20, context=ssl.create_default_context())
b = r.read()
if r.headers.get("Content-Encoding") == "gzip":
    b = gzip.decompress(b)
t = b.decode("utf8", "replace")
print("HEADERS:", {k: v for k, v in r.headers.items() if k.lower() in ("server", "x-powered-by", "set-cookie", "via", "cf-ray", "content-type")})
print("URLS in page:")
for u in sorted(set(re.findall(r"""(?:src|href|action)\s*=\s*["']([^"']+)["']""", t)) | set(re.findall(r"https?://[^\s\"'<>)]+", t))):
    print("  ", u[:200])
print("---- TEXT ----")
print(re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S))[:1500])
print("---- INLINE SCRIPTS ----")
for s in re.findall(r"<script[^>]*>(.*?)</script>", t, flags=re.S)[:5]:
    print(s.strip()[:800])
