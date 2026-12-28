"""A fake DataForSEO server for tests, answering in the documented response format."""
import json
import threading

import httpx

from app.services.keywords.dataforseo import DataForSEOClient


def organic(pos, url, **kw):
    return {"type": "organic", "rank_group": pos, "rank_absolute": pos, "url": url, "domain": url.split("/")[2], **kw}


class FakeDFS:
    def __init__(self, cost=0.002):
        self.serps: dict[str, list] = {}       # keyword -> list of SERP items (any type)
        self.errors: dict[str, tuple] = {}     # keyword -> (http_status, body or None)
        self.volumes: dict[str, dict] = {}
        self.cost = cost
        self.requests: list = []
        self.lock = threading.Lock()
        self.top_status = 20000
        self.task_status = 20000
        self.locations = [{"location_code": 2840, "location_name": "United States", "country_iso_code": "US", "location_type": "Country"},
                          {"location_code": 2356, "location_name": "India", "country_iso_code": "IN", "location_type": "Country"},
                          {"broken": True}]

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        with self.lock:
            self.requests.append((request.method, request.url.path, body, request.headers.get("authorization")))
        path = request.url.path
        if path.endswith("/serp/google/locations"):
            return self._ok(self.locations, 0.0)
        if path.endswith("/serp/google/organic/live/advanced"):
            kw = body[0]["keyword"]
            if kw in self.errors:
                status, payload = self.errors[kw]
                return httpx.Response(status, json=payload) if payload is not None else httpx.Response(status, text="boom")
            items = self.serps.get(kw, [])
            return self._ok([{"keyword": kw, "check_url": f"https://google.com/search?q={kw}", "items": items}], self.cost)
        if path.endswith("/search_volume/live"):
            res = [{"keyword": k, **self.volumes[k]} for k in body[0]["keywords"] if k in self.volumes]
            return self._ok(res, 0.15)
        return httpx.Response(404)

    def _ok(self, result, cost):
        return httpx.Response(200, json={"version": "0.1", "status_code": self.top_status, "status_message": "Ok.",
                                         "cost": cost, "tasks_count": 1, "tasks": [
                                             {"id": "x", "status_code": self.task_status, "status_message": "Task msg",
                                              "cost": cost, "result": result}]})

    def client(self, login="me@x.com", password="s3cret-api-pw"):
        return DataForSEOClient(login, password, "https://api.dataforseo.com", transport=httpx.MockTransport(self.handler))
