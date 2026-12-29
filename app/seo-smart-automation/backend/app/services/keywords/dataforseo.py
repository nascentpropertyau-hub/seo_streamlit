"""DataForSEO client (server side only: the login never reaches the browser).

Endpoints used (verified against the official documentation):
  POST /v3/serp/google/organic/live/advanced        rank of a domain in the organic results; billed per 10 results
  POST /v3/keywords_data/google_ads/search_volume/live   search volume etc. for up to 1000 keywords per request
  GET  /v3/serp/google/locations                    list of location codes (free)

Rules this module keeps:
  * nothing is ever estimated or invented: a failed call raises an error, an unreachable domain gives position None;
  * the 'organic position' is `rank_group` of items whose type is 'organic' (rank_absolute also counts AI
    Overviews, ads, etc., which is not what an SEO means by "position");
  * a SERP call is never retried automatically, because a retry after a timeout could be billed twice.
"""
import base64
from dataclasses import dataclass, field

import httpx

from app.core.config import get_settings
from app.services.url_normalizer import InvalidURL, normalize_domain

OK = 20000   # DataForSEO "Ok." status code (envelope and task level)


class DataForSEOError(Exception):
    pass


class NotConfigured(DataForSEOError):
    pass


@dataclass
class SerpItem:
    position: int          # rank_group among organic results
    domain: str
    url: str


@dataclass
class SerpResult:
    items: list = field(default_factory=list)   # organic items only, in order
    cost: float = 0.0
    check_url: str | None = None


class DataForSEOClient:
    name = "dataforseo"

    def __init__(self, login: str, password: str, base_url: str, transport: httpx.BaseTransport | None = None):
        self.login, self.password, self.base_url = login, password, base_url.rstrip("/")
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.login and self.password)

    # -------------------------------------------------------------- transport
    def _request(self, method: str, path: str, body=None, timeout: float = 120.0) -> dict:
        if not self.configured:
            raise NotConfigured("DataForSEO is not connected. Set DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD on the server.")
        token = base64.b64encode(f"{self.login}:{self.password}".encode()).decode()
        headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}
        try:
            with httpx.Client(transport=self._transport, timeout=timeout, trust_env=False) as http:
                r = http.request(method, self.base_url + path, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise DataForSEOError(f"Could not reach DataForSEO ({type(exc).__name__}). Nothing was recorded.") from exc
        if r.status_code in (401, 403):
            raise DataForSEOError("DataForSEO rejected the login. Check DATAFORSEO_LOGIN and the API password "
                                  "(the API password on the 'API Access' page, not your website password).")
        if r.status_code != 200:
            raise DataForSEOError(f"DataForSEO answered HTTP {r.status_code}.")
        try:
            data = r.json()
        except ValueError as exc:
            raise DataForSEOError("DataForSEO returned an unreadable response.") from exc
        if not isinstance(data, dict):
            raise DataForSEOError("DataForSEO returned an unreadable response.")
        if data.get("status_code") != OK:
            raise DataForSEOError(f"DataForSEO error {data.get('status_code')}: {data.get('status_message')}")
        tasks = data.get("tasks") or []
        if not tasks:
            raise DataForSEOError("DataForSEO returned no task.")
        if tasks[0].get("status_code") != OK:
            raise DataForSEOError(f"DataForSEO task error {tasks[0].get('status_code')}: {tasks[0].get('status_message')}")
        return data

    @staticmethod
    def _cost(data: dict) -> float:
        try:
            return float(data.get("cost") if data.get("cost") is not None else data["tasks"][0].get("cost") or 0)
        except (TypeError, ValueError, KeyError, IndexError):
            return 0.0

    # --------------------------------------------------------------------- API
    def serp(self, keyword: str, location_code: int, language_code: str, device: str, depth: int) -> SerpResult:
        data = self._request("POST", "/v3/serp/google/organic/live/advanced", [{
            "keyword": keyword, "location_code": location_code, "language_code": language_code,
            "device": device, "depth": depth}])
        result = (data["tasks"][0].get("result") or [None])[0]
        if result is None:
            raise DataForSEOError("DataForSEO returned no SERP for this keyword.")
        items = []
        for it in result.get("items") or []:
            if it.get("type") != "organic" or not isinstance(it.get("rank_group"), int) or not it.get("url"):
                continue
            try:
                domain = normalize_domain(it["url"])
            except InvalidURL:
                domain = (it.get("domain") or "").lower().removeprefix("www.")
            items.append(SerpItem(it["rank_group"], domain, it["url"]))
        items.sort(key=lambda i: i.position)
        return SerpResult(items=items, cost=self._cost(data), check_url=result.get("check_url"))

    def search_volume(self, keywords: list[str], location_code: int, language_code: str) -> tuple[dict, float]:
        """{keyword: {search_volume, competition_index, cpc}} for up to 1000 keywords in ONE billed request.
        Keywords Google Ads has no data for are simply absent (never filled with zero)."""
        if not 1 <= len(keywords) <= 1000:
            raise ValueError("1 to 1000 keywords per request")
        data = self._request("POST", "/v3/keywords_data/google_ads/search_volume/live", [{
            "keywords": keywords, "location_code": location_code, "language_code": language_code}], timeout=60.0)
        out = {}
        for row in data["tasks"][0].get("result") or []:
            if row.get("keyword") is None or row.get("search_volume") is None:
                continue
            out[row["keyword"].lower()] = {"search_volume": row["search_volume"],
                                           "competition_index": row.get("competition_index"), "cpc": row.get("cpc")}
        return out, self._cost(data)

    def locations(self) -> list[dict]:
        """Available Google locations (free call): [{code, name, country, type}]."""
        data = self._request("GET", "/v3/serp/google/locations", timeout=60.0)
        out = []
        for row in data["tasks"][0].get("result") or []:
            if isinstance(row.get("location_code"), int) and row.get("location_name"):
                out.append({"code": row["location_code"], "name": row["location_name"],
                            "country": row.get("country_iso_code"), "type": row.get("location_type")})
        return out


def get_client() -> DataForSEOClient:
    """Factory used everywhere (tests replace it with a client backed by a fake transport)."""
    s = get_settings()
    if s.serpapi_api_key:
        from app.services.keywords.serpapi import SerpApiClient
        return SerpApiClient(s.serpapi_api_key)
    return DataForSEOClient(s.dataforseo_login, s.dataforseo_password, s.dataforseo_base_url)
