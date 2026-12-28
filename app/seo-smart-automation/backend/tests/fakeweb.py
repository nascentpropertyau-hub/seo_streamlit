"""An in-memory fake of the web for audit tests (no network).
pages: url -> dict(status=200, body="<html>", ctype="text/html", location=None, ms=120, exc=None)"""
import re
from urllib.parse import urljoin

from app.services.safe_fetcher import FetchResult


class FakeWeb:
    def __init__(self, pages: dict):
        self.pages = pages
        self.requests: list[tuple[str, str]] = []

    def __call__(self, url, method="GET", timeout=20.0, retries=2, **kw):
        chain, current = [], re.sub(r"^(https?://[^/]+)$", r"\1/", url)  # a real server treats '' as '/'
        for _ in range(6):
            self.requests.append((method, current))
            entry = self.pages.get(current)
            if entry is None:
                entry = {"status": 404, "body": "not found"}
            if entry.get("exc"):
                raise entry["exc"]
            status = entry.get("status", 200)
            if status in (301, 302, 307, 308) and entry.get("location"):
                nxt = urljoin(current, entry["location"])
                chain.append((status, current, nxt))
                current = nxt
                continue
            headers = {"content-type": entry.get("ctype", "text/html; charset=utf-8"), **entry.get("headers", {})}
            if entry.get("server"):
                headers["server"] = entry["server"]
            raw = entry.get("body", "")
            body = b"" if method == "HEAD" else (raw if isinstance(raw, bytes) else raw.encode())
            return FetchResult(url, current, status, headers, body, chain, False, entry.get("ms", 120))
        raise AssertionError("redirect loop in fake web")


GOOD_TITLE = "Fresh Sourdough Bakery in Pune - Order Online Today"           # 50 chars
GOOD_DESC = ("Artisan sourdough, pastries and custom cakes baked fresh every morning in Pune. "
             "Order online for same-day delivery.")                          # ~110 chars


def html(title=GOOD_TITLE, desc=GOOD_DESC, h1="Welcome", links=(), imgs='<img src="a.jpg" alt="Loaf">',
         extra_head='<link rel="canonical" href="{canon}"><meta name="viewport" content="width=device-width">',
         canon="https://example.com/", h2="<h2>Menu</h2>"):
    head = ""
    if title is not None:
        head += f"<title>{title}</title>"
    if desc is not None:
        head += f'<meta name="description" content="{desc}">'
    head += extra_head.format(canon=canon)
    body = (f"<h1>{h1}</h1>" if h1 else "") + h2 + imgs + "".join(f'<a href="{l}">link</a>' for l in links)
    return f"<html><head>{head}</head><body>{body}</body></html>"
