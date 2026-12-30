import httpx

from app.services.keywords import maps
from app.services.keywords.serpapi import SerpApiClient

PLACES = [{"title": "Other Homes", "rating": 4.1},
          {"title": "Nascent Property Pty Ltd", "website": "https://www.nascentproperty.com.au/", "phone": "1"}]


def test_places_ranking_and_profile():
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"local_results": PLACES})

    client = SerpApiClient("k", transport=httpx.MockTransport(handler))
    found = maps.places(client, "builder", -33.86, 151.2, pages=3)
    assert len(seen) == 1 and seen[0]["ll"] == "@-33.86,151.2,14z"      # short page: no more requests
    assert [r["Yours"] for r in maps.ranking_rows(found, "Nascent Property")] == ["", "✅"]
    assert maps.is_business(found[1], "Different name", "nascentproperty.com.au")
    assert not maps.is_business(found[0], "")
    status = {r["Detail"]: r["Status"] for r in maps.profile_checks(found[1])}
    assert status["Phone"].endswith("Found") and status["Address"].endswith("Missing")


def test_no_results():
    body = {"error": "Google hasn't returned any results for this query."}
    client = SerpApiClient("k", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    assert maps.places(client, "x", 0.0, 0.0) == []
