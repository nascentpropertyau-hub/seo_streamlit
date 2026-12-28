"""One link in, one "SEO Audit Report" out: checks the given page and builds the Word file."""
import io
import re
import uuid
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from docx import Document

from app.services.safe_fetcher import UnsafeURLError, fetch as safe_fetch

TITLE_MIN, TITLE_MAX = 30, 60
DESC_MIN, DESC_MAX = 120, 160
MAX_PAGE = 5 * 1024 * 1024


class ReportError(Exception):
    pass


def _clean(text) -> str:
    """Single spaces, and no control characters (Word files cannot hold them)."""
    text = re.sub(r"\s+", " ", str(text or ""))
    return re.sub(r"[\x00-\x1f\ud800-\udfff\ufffe\uffff]", "", text).strip()


def _meta(soup, name: str) -> str:
    tag = soup.find("meta", attrs={"name": re.compile(rf"^{name}$", re.I)})
    return _clean(tag.get("content")) if tag else ""


def _try(fetch, url):
    try:
        return fetch(url, timeout=10.0, retries=0)
    except (UnsafeURLError, httpx.HTTPError):
        return None


def _length_issue(length: int, low: int, high: int) -> str:
    if length < low:
        return f"❌ Missing or too short (<{low} chars)"
    if length > high:
        return f"⚠️ Too long (>{high} chars), may be cut off"
    return "✅ Looks Good"


def _analytics(soup, scripts: str, fetch) -> str:
    direct = r"google-analytics\.com|gtag/js\?id=(G|UA)-|gtag\(\s*['\"]config['\"]\s*,\s*['\"](G|UA)-"
    if re.search(direct, scripts):
        return "✅ Present"
    containers = sorted(set(re.findall(r"GTM-[A-Z0-9]{4,}", str(soup))))
    for container in containers[:3]:
        res = _try(fetch, f"https://www.googletagmanager.com/gtm.js?id={container}")
        if res and res.status_code == 200 and re.search(rb"[\"'](G-[A-Z0-9]{8,12}|UA-\d{4,}-\d+)[\"']", res.body):
            return "✅ Present (via Tag Manager)"
    return "⚠️ Check Tag Manager" if containers else "❌ Missing"


def build_report(url: str, fetch=safe_fetch) -> dict:
    url = (url or "").strip()
    if not url:
        raise ReportError("Enter a link first.")
    if "://" not in url:
        url = "https://" + url
    try:
        res = fetch(url, max_bytes=MAX_PAGE)
    except (UnsafeURLError, httpx.HTTPError, ValueError) as exc:
        raise ReportError(f"Could not open the link: {exc or type(exc).__name__}") from exc
    if res.status_code >= 400:
        # An error or bot-block page would give a misleading report.
        raise ReportError(f"The website answered with HTTP {res.status_code}, so the page could not be audited.")

    soup = BeautifulSoup(res.body, "html.parser")
    final = res.final_url
    title = _clean(soup.title.get_text()) if soup.title else ""
    desc = _meta(soup, "description")

    no_alt = [urljoin(final, i.get("src") or i.get("data-src") or "") for i in soup.find_all("img")
              if not i.has_attr("alt")]

    social = any(str(m.get("property") or m.get("name") or "").lower().startswith(("og:", "twitter:"))
                 for m in soup.find_all("meta"))
    scripts = " ".join(f"{s.get('src', '')} {s.string or ''}" for s in soup.find_all("script"))
    analytics = _analytics(soup, scripts, fetch)
    favicon = any("icon" in " ".join(l.get("rel") or []).lower() for l in soup.find_all("link"))
    if not favicon:
        icon = _try(fetch, urljoin(final, "/favicon.ico"))
        favicon = bool(icon and icon.status_code == 200 and icon.body)

    structured = bool(soup.find("script", type=re.compile(r"ld\+json", re.I))
                      or soup.find(attrs={"itemscope": True}) or soup.find(attrs={"typeof": True}))
    missing = _try(fetch, urljoin(final, f"/seo-check-{uuid.uuid4().hex}"))
    if missing is None:
        custom_404 = "⚠️ Could not check"
    else:
        custom_404 = "✅ Exists" if missing.status_code == 404 and len(missing.body) > 512 else "❌ Missing"

    robots = f"{_meta(soup, 'robots')} {_meta(soup, 'googlebot')} {res.headers.get('x-robots-tag', '')}".lower()

    def mark(ok, yes, no):
        return f"✅ {yes}" if ok else f"❌ {no}"

    return {
        "url": _clean(final),
        "title": [
            ("Title", title or "❌ Missing"),
            ("Length", f"{len(title)} characters"),
            ("Issue", _length_issue(len(title), TITLE_MIN, TITLE_MAX)),
            ("Recommendation", "Keep title between 50-60 chars, include primary keywords, and ensure uniqueness."),
        ],
        "description": [
            ("Meta Description", desc or "❌ Missing"),
            ("Length", f"{len(desc)} characters"),
            ("Issue", _length_issue(len(desc), DESC_MIN, DESC_MAX)),
            ("Recommendation",
             "Keep description between 140-160 chars, make it compelling and include keywords."),
        ],
        "missing_alt": [_clean(src) for src in no_alt],
        "checks": [
            ("Social Media Meta Tags", mark(social, "Present", "Missing"), "Add OG/Twitter tags for better sharing."),
            ("Google Analytics", analytics, "Add GA tracking to monitor traffic."),
            ("Favicon", mark(favicon, "Present", "Missing"), "Add favicon.ico for branding."),
            ("Google Search Console", "✅ Verified" if _meta(soup, "google-site-verification") else "⚠️ Not detectable from page",
             "Verify property in GSC."),
            ("HTTPS / SSL", mark(final.lower().startswith("https://"), "Secure", "Not Secure"),
             "Use SSL certificate for trust and SEO."),
            ("Structured Data", mark(structured, "Found", "Not Found"), "Add schema markup."),
            ("Custom 404 Page", custom_404, "Create branded 404 page."),
            ("Noindex Tag", mark("noindex" in robots, "Present", "Not Present"), "Remove if indexing is needed."),
            ("Nofollow Tag", mark("nofollow" in robots, "Present", "Not Present"), "Review nofollow usage."),
        ],
    }


def to_docx(report: dict) -> bytes:
    doc = Document()

    def table(rows, style="Light Grid Accent 1"):
        t = doc.add_table(rows=len(rows), cols=len(rows[0]))
        t.style = style
        for cells, values in zip(t.rows, rows):
            for cell, value in zip(cells.cells, values):
                cell.text = value

    doc.add_heading("📊 SEO Audit Report", 0)
    doc.add_paragraph(f"URL Analyzed: {report['url']}")
    doc.add_heading("1. Meta Title Audit", 1)
    table(report["title"])
    doc.add_heading("2. Meta Description Audit", 1)
    table(report["description"])
    doc.add_heading("3. Missing Image Alt Text", 1)
    if report["missing_alt"]:
        doc.add_paragraph(f"❌ {len(report['missing_alt'])} image(s) missing alt text:")
        for src in report["missing_alt"]:
            doc.add_paragraph(src, style="List Bullet")
    else:
        doc.add_paragraph("✅ All images have alt text.")
    doc.add_heading("4. Advanced SEO Checks", 1)
    table([("Check", "Status", "Recommendation"), *report["checks"]], "Medium Grid 1 Accent 1")
    doc.add_paragraph("\n✅ End of Report")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
