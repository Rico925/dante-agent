"""NEWS SELF-CHECK — top-source feeds parse, age correctly, and fetch live.

Run:
    source .venv/bin/activate && python tests_news.py
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dante import mcp_tools
from dante.mcp_tools import _ago, _rss_feed

# 1. relative dates: the old inline parser always returned '' (datetime.UTC
#    is 3.11+, and strptime leaves the datetime naive) — this must not regress
assert _ago("") == "" and _ago("not a date") == "", "unreadable date not empty"
assert re.match(r"^\d+d ago$", _ago("Sat, 21 Nov 2026 07:30:00 GMT")), \
    _ago("Sat, 21 Nov 2026 07:30:00 GMT")
assert re.match(r"^\d+d ago$", _ago("2026-11-21T07:30:00+00:00")), \
    "ISO (dc:date) age failed"
assert re.match(r"^(just now|\d+h ago|\d+d ago)$",
                _ago("Fri, 27 Nov 2026 07:30:00 GMT")), "RFC822 age failed"
print("[1] relative dates: RFC822 + ISO ................. OK")

# 2. parsing: plain RSS 2.0 and namespaced RDF (DW-style) through ONE path
RSS2 = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>First story</title><pubDate>Sat, 21 Nov 2026 07:30:00 GMT</pubDate></item>
<item><title>Second story</title><pubDate>Fri, 20 Nov 2026 07:30:00 GMT</pubDate></item>
</channel></rss>"""
RDF = (b'<?xml version="1.0"?>'
       b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'
       b' xmlns="http://purl.org/rss/1.0/"'
       b' xmlns:dc="http://purl.org/dc/elements/1.1/">'
       b"<channel><title>DW</title></channel>"
       b"<item><title>European council meets</title>"
       b"<dc:date>2026-11-21T07:30:00+00:00</dc:date></item></rdf:RDF>")


class _Resp:
    def __init__(self, content):
        self.content = content


_orig_get = mcp_tools.requests.get
try:
    mcp_tools.requests.get = lambda *a, **k: _Resp(RSS2)
    h = _rss_feed("BBC", "http://fixture", 2)
    assert [x["title"] for x in h] == ["First story", "Second story"], h
    assert h[0]["publisher"] == "BBC" and h[0]["when"].endswith("d ago"), h[0]
    mcp_tools.requests.get = lambda *a, **k: _Resp(RDF)
    d = _rss_feed("DW", "http://fixture", 2)
    assert d and d[0]["title"] == "European council meets", d
    assert d[0]["when"].endswith("d ago"), f"dc:date age missing: {d[0]}"
finally:
    mcp_tools.requests.get = _orig_get
print("[2] parsing: RSS 2.0 + namespaced RDF ............. OK")

# 3. live: default = spread across top sources, with populated ages
out = json.loads(mcp_tools.dispatch("news_now", {}))
assert not out.get("error"), out
assert out["count"] >= 4, out
pubs = {h["publisher"] for h in out["headlines"]}
assert len(pubs) >= 3, f"not a spread of top sources: {pubs}"
assert any(h["when"] for h in out["headlines"]), "live ages all empty"
print(f"[3] live top stories: {out['count']} from {sorted(pubs)}")

# 4. named source works; unknown source lists what exists (no crash)
one = json.loads(mcp_tools.dispatch("news_now", {"source": "bbc"}))
assert one.get("topic") == "BBC" and one["count"] >= 1, one
bad = json.loads(mcp_tools.dispatch("news_now", {"source": "nytimes"}))
assert "unknown" in bad.get("error", "") and bad.get("sources"), bad
print(f"[4] source='bbc' -> {one['count']} headlines; bad source guarded .. OK")

# 5. topic search still routes to Google News
top = json.loads(mcp_tools.dispatch("news_now", {"topic": "openai"}))
assert top["count"] >= 1, top
print(f"[5] topic search (Google News): {top['count']} headlines ....... OK")

print("\nNEWS CHECKS GREEN — top sources, daily news, keyless.")
