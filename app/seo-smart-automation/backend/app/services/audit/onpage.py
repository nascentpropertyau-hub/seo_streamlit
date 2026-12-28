"""On-page SEO checker: parses one HTML page and reports errors, warnings and recommendations."""
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.services.audit.types import Issue
from app.services.url_normalizer import InvalidURL, normalize_domain, normalize_url

TITLE_MIN, TITLE_MAX = 30, 60
DESC_MIN, DESC_MAX = 70, 160


def _norm_text(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def _same_domain(a: str, b: str) -> bool:
    try:
        return normalize_domain(a) == normalize_domain(b)
    except InvalidURL:
        return False


def analyze_page(url: str, html: str, site_domain_url: str) -> tuple[dict, list[Issue], list[str]]:
    """Returns (metrics, issues, internal_link_urls)."""
    soup = BeautifulSoup(html, "html.parser")
    issues: list[Issue] = []
    add = lambda sev, code, msg, **d: issues.append(Issue("onpage", sev, code, msg, url, d or None))  # noqa: E731

    title = _norm_text(soup.title.get_text() if soup.title else "")
    desc_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    desc = _norm_text(desc_tag.get("content") if desc_tag else "")
    h1s, h2s = soup.find_all("h1"), soup.find_all("h2")
    imgs = soup.find_all("img")
    missing_alt = [i for i in imgs if not i.has_attr("alt")]
    canon_tags = [l for l in soup.find_all("link") if "canonical" in [x.lower() for x in (l.get("rel") or [])]]
    robots_tag = soup.find("meta", attrs={"name": re.compile(r"^robots$", re.I)})
    robots = _norm_text(robots_tag.get("content") if robots_tag else "").lower()
    viewport = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})

    # ---- title
    if not title:
        add("error", "title_missing", "The page has no <title>.")
    elif len(title) < TITLE_MIN:
        add("warning", "title_short", f"The title is short ({len(title)} characters; aim for {TITLE_MIN}-{TITLE_MAX}).")
    elif len(title) > TITLE_MAX:
        add("warning", "title_long", f"The title is long ({len(title)} characters; it may be cut off in results).")
    # ---- meta description
    if not desc:
        add("error", "meta_description_missing", "The page has no meta description.")
    elif len(desc) < DESC_MIN:
        add("warning", "meta_description_short", f"The meta description is short ({len(desc)} characters).")
    elif len(desc) > DESC_MAX:
        add("warning", "meta_description_long", f"The meta description is long ({len(desc)} characters).")
    # ---- headings
    if not h1s:
        add("error", "h1_missing", "The page has no H1 heading.")
    elif len(h1s) > 1:
        add("warning", "h1_multiple", f"The page has {len(h1s)} H1 headings; use one.")
    if not h2s:
        add("recommendation", "h2_missing", "No H2 headings. Subheadings help structure the content.")
    # ---- images
    if missing_alt:
        add("warning", "image_alt_missing", f"{len(missing_alt)} of {len(imgs)} images have no alt attribute.",
            count=len(missing_alt))
    # ---- canonical
    canonical = None
    if len(canon_tags) > 1:
        add("error", "canonical_multiple", "The page declares more than one canonical URL.")
    if canon_tags:
        canonical = urljoin(url, canon_tags[0].get("href") or "")
        try:
            if normalize_url(canonical) != normalize_url(url):
                add("warning", "canonical_other_url", f"The canonical URL points to a different page: {canonical}",
                    canonical=canonical)
        except InvalidURL:
            add("error", "canonical_invalid", "The canonical URL is not a valid URL.")
    else:
        add("warning", "canonical_missing", "The page has no canonical tag.")
    # ---- robots meta
    if "noindex" in robots:
        add("warning", "noindex", "The page is set to noindex and will not appear in search results.")
    if "nofollow" in robots:
        add("warning", "nofollow", "The page is set to nofollow: links on it pass no signals.")
    if not viewport:
        add("recommendation", "viewport_missing", "No viewport meta tag; the page may not display well on mobile.")

    # ---- links
    internal, external = [], 0
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(url, href).split("#")[0]
        if not absolute.lower().startswith(("http://", "https://")):
            continue
        if _same_domain(absolute, site_domain_url):
            internal.append(absolute)
        else:
            external += 1
    metrics = {
        "url": url, "title": title or None, "meta_description": desc or None, "h1_count": len(h1s),
        "h2_count": len(h2s), "images_total": len(imgs), "images_missing_alt": len(missing_alt),
        "canonical": canonical, "robots_meta": robots or None,
        "internal_links": len(internal), "external_links": external,
    }
    return metrics, issues, internal


def find_duplicates(pages: list[dict]) -> list[Issue]:
    """Duplicate titles / meta descriptions across crawled pages."""
    issues = []
    for field_name, code, label in (("title", "duplicate_title", "title"),
                                    ("meta_description", "duplicate_description", "meta description")):
        groups: dict[str, list[str]] = {}
        for p in pages:
            value = _norm_text(p.get(field_name)).lower()
            if value:
                groups.setdefault(value, []).append(p["url"])
        for urls in (g for g in groups.values() if len(g) > 1):
            for u in urls:
                issues.append(Issue("onpage", "warning", code,
                                    f"The same {label} is used on {len(urls)} pages.", u,
                                    {"also_on": [x for x in urls if x != u][:10]}))
    return issues
