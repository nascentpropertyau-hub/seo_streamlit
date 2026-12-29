import httpx
import pytest

from app.services.keywords.dataforseo import DataForSEOError
from app.services.keywords.serpapi import SerpApiClient


def client(handler):
    return SerpApiClient("secret-key", transport=httpx.MockTransport(handler))


def test_positions_continue_across_pages(monkeypatch):
    seen = []

    def handler(request):
        start = int(request.url.params["start"])
        seen.append(dict(request.url.params))
        rows = [{"position": i + 1, "link": f"https://site{start + i}.com/"} for i in range(10)]
        return httpx.Response(200, json={"organic_results": rows, "serpapi_pagination": {"next": "x"}})

    monkeypatch.setattr(SerpApiClient, "_location_name", staticmethod(lambda code: "Sydney,New South Wales,Australia"))
    items = client(handler).serp("q", 1, "en", "mobile", 20).items
    assert [i.position for i in items] == list(range(1, 21))
    assert items[10].domain == "site10.com"
    assert (seen[0]["gl"], seen[0]["device"], len(seen)) == ("au", "mobile", 2)
    assert (seen[0]["google_domain"], seen[0]["nfpr"], seen[0]["no_cache"]) == ("google.com.au", "1", "true")


def test_no_results_is_not_an_error():
    body = {"error": "Google hasn't returned any results for this query."}
    assert client(lambda r: httpx.Response(200, json=body)).search("site:x.com") == ([], None)


@pytest.mark.parametrize("status", [401, 429, 500])
def test_errors_never_show_the_key(status):
    with pytest.raises(DataForSEOError) as exc:
        client(lambda r: httpx.Response(status, json={"error": "bad"})).search("q")
    assert "secret-key" not in str(exc.value)


def test_locations():
    rows = [{"google_id": 2356, "canonical_name": "India", "country_code": "IN", "target_type": "Country"}]
    assert client(lambda r: httpx.Response(200, json=rows)).search_locations("ind")[0]["code"] == 2356
