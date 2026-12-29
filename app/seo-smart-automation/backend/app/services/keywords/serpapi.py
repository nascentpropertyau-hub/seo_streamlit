"""SerpApi client (server side only: the key never reaches the browser).

Used for keyword positions and for the index check. Each results page of 10 is one search from the SerpApi
plan. The Locations and Account calls are free. SerpApi does not provide search volume.
Error messages never include the request address, because it contains the API key.
"""
import httpx

from app.services.keywords.dataforseo import DataForSEOClient, DataForSEOError, SerpItem, SerpResult
from app.services.url_normalizer import InvalidURL, normalize_domain

BASE = "https://serpapi.com"
# Country codes for Google's "gl" parameter, by the last part of the location name.
COUNTRIES = {"united states": "us", "united kingdom": "uk", "india": "in", "australia": "au", "canada": "ca",
             "new zealand": "nz", "singapore": "sg", "united arab emirates": "ae", "ireland": "ie",
             "germany": "de", "france": "fr", "south africa": "za"}
GOOGLE_DOMAINS = {"us": "google.com", "uk": "google.co.uk", "in": "google.co.in", "au": "google.com.au",
                  "ca": "google.ca", "nz": "google.co.nz", "sg": "google.com.sg", "ae": "google.ae",
                  "ie": "google.ie", "de": "google.de", "fr": "google.fr", "za": "google.co.za"}


class SerpApiClient(DataForSEOClient):
    """Same methods as the DataForSEO client, so ranking checks work with either."""
    name = "serpapi"

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None):
        super().__init__("", "", BASE, transport)
        self.api_key = api_key

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _get(self, path: str, params: dict) -> dict | list:
        try:
            with httpx.Client(transport=self._transport, timeout=90.0, trust_env=False) as http:
                r = http.get(BASE + path, params=params)
        except httpx.HTTPError as exc:
            raise DataForSEOError(f"Could not reach SerpApi ({type(exc).__name__}). Nothing was recorded.") from None
        if r.status_code == 401:
            raise DataForSEOError("SerpApi rejected the key. Check SERPAPI_API_KEY in the app secrets.")
        if r.status_code == 429:
            raise DataForSEOError("SerpApi limit reached: no searches left, or too many in the last hour.")
        try:
            data = r.json()
        except ValueError:
            raise DataForSEOError(f"SerpApi returned an unreadable response (HTTP {r.status_code}).") from None
        if r.status_code != 200:
            message = data.get("error") if isinstance(data, dict) else None
            raise DataForSEOError(f"SerpApi error (HTTP {r.status_code}): {message or 'request failed'}")
        return data

    def search(self, query: str, pages: int = 1, **extra) -> tuple[list[dict], int | None]:
        """(organic results in order, Google's estimated total or None)."""
        results, total = [], None
        for page in range(pages):
            data = self._get("/search.json", {"engine": "google", "q": query, "start": page * 10,
                                              "api_key": self.api_key, **extra})
            found = data.get("organic_results") or []
            if data.get("error") and not found and "hasn't returned any results" not in data["error"]:
                raise DataForSEOError(f"SerpApi error: {data['error']}")
            if page == 0:
                total = (data.get("search_information") or {}).get("total_results")
            results += [r for r in found if r.get("link")]
            if not found or not (data.get("serpapi_pagination") or {}).get("next"):
                break
        return results, total

    def serp(self, keyword: str, location_code: int, language_code: str, device: str, depth: int) -> SerpResult:
        name = self._location_name(location_code)
        extra = {"hl": language_code, "device": device, "nfpr": 1, "no_cache": "true"}
        if name:
            extra["location"] = name
            if country := COUNTRIES.get(name.split(",")[-1].strip().lower()):
                extra["gl"] = country
                extra["google_domain"] = GOOGLE_DOMAINS[country]
        results, _ = self.search(keyword, pages=-(-depth // 10), **extra)
        items = []
        for row in results[:depth]:
            try:
                domain = normalize_domain(row["link"])
            except InvalidURL:
                continue
            items.append(SerpItem(len(items) + 1, domain, row["link"]))
        return SerpResult(items=items, cost=0.0)

    @staticmethod
    def _location_name(location_code: int) -> str | None:
        """The name saved with the keyword for this Google location code."""
        from sqlalchemy import select

        from app.db.models import Keyword
        from app.db.session import SessionLocal
        with SessionLocal() as db:
            name = db.scalar(select(Keyword.location_name).where(Keyword.location_code == location_code).limit(1))
        return name or ("United States" if location_code == 2840 else None)

    def search_locations(self, q: str) -> list[dict]:
        rows = self._get("/locations.json", {"q": q, "limit": 25})
        return [{"code": int(r["google_id"]), "name": r["canonical_name"], "country": r.get("country_code"),
                 "type": r.get("target_type")}
                for r in rows if str(r.get("google_id", "")).isdigit() and r.get("canonical_name")]

    def searches_left(self) -> int | None:
        return self._get("/account.json", {"api_key": self.api_key}).get("total_searches_left")

    def search_volume(self, keywords, location_code, language_code):
        raise DataForSEOError("SerpApi does not provide search volume.")
