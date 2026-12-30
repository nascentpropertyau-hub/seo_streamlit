"""Local SEO through SerpApi's Google Maps results: local ranking and business profile check.
Each page of up to 20 places is one search from the SerpApi plan."""
import re
from urllib.parse import urlsplit

PAGE_SIZE = 20


def places(client, query: str, lat: float, lng: float, pages: int = 1, language: str = "en") -> list[dict]:
    """Places in Google Maps order, searched from the given point."""
    found: list[dict] = []
    for page in range(pages):
        data = client._get("/search.json", {
            "engine": "google_maps", "type": "search", "q": query, "ll": f"@{lat},{lng},14z", "hl": language,
            "start": page * PAGE_SIZE, "no_cache": "true", "api_key": client.api_key})
        rows = data.get("local_results") or []
        if not rows and page == 0 and data.get("place_results"):    # a single exact match
            rows = [data["place_results"]]
        error = data.get("error")
        if error and not rows and "hasn't returned any results" not in error:
            from app.services.keywords.dataforseo import DataForSEOError
            raise DataForSEOError(f"SerpApi error: {error}")
        found += rows
        if len(rows) < PAGE_SIZE:
            break
    return found


def _plain(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _host(url) -> str:
    url = str(url or "").strip().lower()
    return (urlsplit(url if "://" in url else "https://" + url).hostname or "").removeprefix("www.")


def is_business(place: dict, name: str, website: str = "") -> bool:
    """Same website, or the whole business name appears in the listing title."""
    if website and _host(website) and _host(place.get("website")) == _host(website):
        return True
    wanted = _plain(name)
    return bool(wanted) and f" {wanted} " in f" {_plain(place.get('title'))} "


def ranking_rows(found: list[dict], name: str, website: str = "") -> list[dict]:
    return [{"Position": i, "Business": p.get("title", ""), "Yours": "✅" if is_business(p, name, website) else "",
             "Rating": p.get("rating"), "Reviews": p.get("reviews"), "Category": p.get("type", ""),
             "Address": p.get("address", ""), "Phone": p.get("phone", ""), "Website": p.get("website", "")}
            for i, p in enumerate(found, 1)]


def profile_checks(place: dict) -> list[dict]:
    hours = place.get("operating_hours") or place.get("hours")
    if isinstance(hours, dict):
        hours = "; ".join(f"{day}: {value}" for day, value in hours.items())
    fields = [("Business name", place.get("title")), ("Category", place.get("type")),
              ("Address", place.get("address")), ("Phone", place.get("phone")), ("Website", place.get("website")),
              ("Opening hours", hours), ("Rating", place.get("rating")), ("Review count", place.get("reviews"))]
    return [{"Detail": label, "Value": "" if value is None else str(value),
             "Status": "✅ Found" if value not in (None, "") else "⚠️ Missing"} for label, value in fields]
