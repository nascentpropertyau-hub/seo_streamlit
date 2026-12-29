"""Whole-site crawl producing the rows for the 10 SEO audit tables."""
import re
import time
from urllib.parse import urldefrag, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from app.services.safe_fetcher import USER_AGENT, UnsafeURLError, fetch as safe_fetch

MAX_CHECKS = 800  # links and images requested beyond the crawled pages
ASSET = re.compile(r"\.(pdf|jpe?g|png|gif|webp|svg|zip|css|js|mp4|mp3|ico|xml|docx?|xlsx?)$", re.I)
MODULES = ["Meta Title", "Meta Description", "H1", "H2", "Image Alt Text", "Linked Images",
           "Internal Links", "External Links", "Broken Links", "Broken Images", "Canonical Tags"]


def _clean(v) -> str:
    return " ".join(str(v or "").split())


def _abs(base: str, href: str) -> str | None:
    """Absolute http(s) URL without fragment, or None."""
    try:
        p = urlsplit(urldefrag(urljoin(base, href.strip()))[0])
        if p.scheme not in ("http", "https") or not p.netloc:
            return None
        return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))
    except ValueError:
        return None


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def crawl_site(start: str, max_pages: int = 100, fetch=safe_fetch, delay: float = 0.3, progress=None) -> dict:
    start = _abs("", start if "://" in start else "https://" + start.strip())
    if not start:
        raise ValueError("Enter a valid website link.")

    def get(url, method="GET"):
        time.sleep(delay)
        try:
            r = fetch(url, method=method, timeout=12.0, retries=1)
            if method == "HEAD" and r.status_code >= 400:  # many servers answer HEAD wrongly
                return get(url)
            return r
        except (UnsafeURLError, httpx.HTTPError, ValueError):
            return None

    robots_by_site: dict = {}

    def allowed(url):
        p = urlsplit(url)
        site = f"{p.scheme}://{p.netloc}"
        if site not in robots_by_site:
            rp, r = RobotFileParser(), get(site + "/robots.txt")
            rp.parse(r.body.decode("utf-8", "replace").splitlines() if r and r.status_code == 200 else [])
            robots_by_site[site] = rp
        return robots_by_site[site].can_fetch(USER_AGENT, url)

    queue, queued, pages, seen, skipped = [start], {start}, [], {}, 0
    domain = _host(start)
    while queue and len(pages) < max_pages:
        url = queue.pop(0)
        if not allowed(url):
            skipped += 1
            continue
        r = get(url)
        seen[url] = r and (r.status_code, r.headers)
        if not r:
            continue
        final = _abs("", r.final_url) or url
        if url == start:
            domain = _host(final)  # the site may redirect to its real domain
        if final != url and final in seen:
            continue
        seen[final] = seen[url]
        queued.add(final)
        ctype = r.headers.get("content-type", "")
        if r.status_code >= 400 or (ctype and "html" not in ctype) or _host(final) != domain:
            continue
        soup = BeautifulSoup(r.body, "html.parser")
        base_tag = soup.find("base", href=True)
        base = urljoin(final, base_tag["href"]) if base_tag else final
        pages.append((final, r.status_code, r.headers, soup, base))
        if progress:
            progress(len(pages), max_pages, final)
        for a in soup.find_all("a", href=True):
            link = _abs(base, a["href"])
            if link and _host(link) == domain and link not in queued and not ASSET.search(urlsplit(link).path):
                queued.add(link)
                queue.append(link)
    if not pages:
        raise ValueError("No page could be crawled. The site may be unreachable, blocking crawlers, "
                         "or disallowing them in robots.txt.")

    checks = 0

    def status(url):
        """(status code | 'No response' | 'Not checked', headers)"""
        nonlocal checks
        if url not in seen:
            if checks >= MAX_CHECKS or (_host(url) == domain and not allowed(url)):
                return "Not checked", {}
            checks += 1
            if progress:
                progress(len(pages), max_pages, "Checking " + url)
            r = get(url, "HEAD")
            seen[url] = r and (r.status_code, r.headers)
        return seen[url] or ("No response", {})

    def broken(code):
        return code == "No response" or (isinstance(code, int) and code >= 400)

    t = {m: [] for m in MODULES}
    images: dict = {}
    for url, code, headers, soup, base in pages:
        def texts(module, values, name):
            row = {"Address": url, "Occurrences": len(values)}
            for i, v in enumerate(values or [""], 1):
                row[f"{name}{i}"] = v
                row[f"{name}{i} Length"] = len(v)
            t[module].append(row)

        def metas(name):
            return [_clean(m.get("content")) for m in soup.find_all("meta", attrs={"name": re.compile(f"^{name}$", re.I)})]

        texts("Meta Title", [_clean(x.get_text()) for x in soup.find_all("title") if not x.find_parent("svg")], "Title ")
        texts("Meta Description", metas("description"), "Meta Description ")
        for tag in ("H1", "H2"):
            texts(tag, [_clean(h.get_text(" ")) for h in soup.find_all(tag.lower())], f"{tag}-")

        for img in soup.find_all("img"):
            src = img.get("src", "")
            if not src or src.startswith("data:"):
                src = img.get("data-src") or (img.get("srcset", "").split() or [src])[0]
            src = _abs(base, src) if src and not src.startswith("data:") else None
            alt = _clean(img.get("alt")) if img.has_attr("alt") else None
            if src:
                images.setdefault((url, src), alt)
            a = img.find_parent("a", href=True)
            if a and _abs(base, a["href"]):
                t["Linked Images"].append({
                    "Page": url, "Image Link": _abs(base, a["href"]),
                    "Image Anchor Text": _clean(a.get_text(" ") or a.get("title") or a.get("aria-label")),
                    "Image Alt Text": "(missing)" if alt is None else alt or "(empty)"})

        bad = []
        for a in soup.find_all("a", href=True):
            link = _abs(base, a["href"])
            if not link:
                continue
            inner = a.find("img")
            anchor = _clean(a.get_text(" ") or a.get("aria-label") or a.get("title") or (inner and inner.get("alt")))
            kind = "Internal" if _host(link) == domain else "External"
            sc = status(link)[0]
            if kind == "External":
                rel = " ".join(a.get("rel") or []).lower()
                follow = next((x for x in ("sponsored", "ugc", "nofollow") if x in rel), "dofollow")
                t["External Links"].append({"Page": url, "External URL": link, "Anchor Text": anchor,
                                            "Status": str(sc), "Link Type": follow})
            elif isinstance(sc, int) and 400 <= sc < 500:
                bad.append((link, anchor))
            if broken(sc):
                t["Broken Links"].append({"Source Page": url, "Broken URL": link, "Status Code": str(sc),
                                          "Anchor Text": anchor, "Link Type": kind})
        for link, anchor in bad or [("", "")]:
            t["Internal Links"].append({"Page": url, "Status": str(code),
                                        "Internal Outlinks to 4xx": link, "Anchor Text": anchor})

        cans = [link.get("href", "").strip() for link in soup.find_all("link", href=True)
                if "canonical" in [x.lower() for x in (link.get("rel") or [])]]
        header = re.search(r'<([^>]*)>\s*;\s*rel="?canonical', headers.get("link", ""), re.I)
        if header:
            cans.append(header.group(1))
        target = _abs(base, cans[0]) if cans and cans[0] else None
        if not cans:
            state = "Missing"
        elif len(cans) > 1:
            state = "Multiple"
        elif not target:
            state = "Invalid URL"
        else:
            state = "Self-referencing" if target == url else "Points to another page"
        robots = " ".join(metas("robots") + [headers.get("x-robots-tag", "")]).lower()
        index = ("Non-indexable (noindex)" if "noindex" in robots or "none" in re.split(r"[,\s]+", robots)
                 else "Canonicalised" if state == "Points to another page" else "Indexable")
        t["Canonical Tags"].append({"Page URL": url, "Canonical URL": " | ".join(cans),
                                    "Canonical Status": state, "Indexability": index})

    for (page, src), alt in images.items():
        code, headers = status(src)
        ctype = headers.get("content-type", "")
        size = headers.get("content-length", "")
        shown = "(missing)" if alt is None else alt or "(empty)"
        t["Image Alt Text"].append({"Image URL": src, "Page": page, "Image Alt Text": shown,
                                    "Image Size": round(int(size) / 1024, 1) if size.isdigit() else None,
                                    "Image View": src})
        if broken(code) or (code == 200 and ctype and not ctype.startswith("image/")):
            t["Broken Images"].append({"Page": page, "Image URL": src, "Alt Text": shown,
                                       "Status Code": str(code), "Image Preview": src})
    return {"tables": t, "pages": len(pages), "skipped": skipped, "left": len(queue), "checks": checks}
