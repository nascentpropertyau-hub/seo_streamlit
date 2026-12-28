"""Google PageSpeed Insights API client (free API key, server side only).

Docs: https://developers.google.com/speed/docs/insights/v5/get-started
Request:  GET https://www.googleapis.com/pagespeedonline/v5/runPagespeed?url=...&strategy=mobile|desktop&category=performance&key=...
We only read fields that exist in the response and never invent missing ones:
a metric that Google did not return is simply absent.
"""
import time

import httpx

PSI_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

# (good_up_to, poor_above): Google's published Core Web Vitals / Lighthouse thresholds.
THRESHOLDS = {
    "lcp_ms": (2500, 4000), "inp_ms": (200, 500), "cls": (0.1, 0.25),
    "fcp_ms": (1800, 3000), "ttfb_ms": (800, 1800),
}
# metric -> (field-data key in loadingExperience.metrics, lab audit id)
SOURCES = {
    "lcp_ms": ("LARGEST_CONTENTFUL_PAINT_MS", "largest-contentful-paint"),
    "inp_ms": ("INTERACTION_TO_NEXT_PAINT", None),            # INP exists only as field data
    "cls": ("CUMULATIVE_LAYOUT_SHIFT_SCORE", "cumulative-layout-shift"),
    "fcp_ms": ("FIRST_CONTENTFUL_PAINT_MS", "first-contentful-paint"),
    "ttfb_ms": ("EXPERIMENTAL_TIME_TO_FIRST_BYTE", "server-response-time"),
}


class PageSpeedNotConfigured(Exception):
    pass


class PageSpeedError(Exception):
    pass


def rate_metric(name: str, value: float) -> str:
    good, poor = THRESHOLDS[name]
    return "good" if value <= good else ("poor" if value > poor else "needs_improvement")


def rate_score(score: int) -> str:
    return "good" if score >= 90 else ("needs_improvement" if score >= 50 else "poor")


def _default_get(params: dict) -> dict:
    last = None
    for attempt in range(3):
        try:
            r = httpx.get(PSI_URL, params=params, timeout=90.0)
            if r.status_code == 429 or r.status_code >= 500:
                last = f"Google returned HTTP {r.status_code}"
            elif r.status_code >= 400:
                try:
                    msg = r.json().get("error", {}).get("message", "")
                except ValueError:
                    msg = ""
                raise PageSpeedError(f"Google rejected the request (HTTP {r.status_code}): {msg}".strip())
            else:
                return r.json()
        except httpx.HTTPError as exc:
            last = type(exc).__name__  # never include str(exc): it contains the URL with the API key
        time.sleep(2 ** attempt)
    raise PageSpeedError(f"PageSpeed API unavailable: {last}")


def run_pagespeed(url: str, strategy: str, api_key: str, http_get=_default_get) -> dict:
    if not api_key:
        raise PageSpeedNotConfigured("PAGESPEED_API_KEY is not set")
    data = http_get({"url": url, "strategy": strategy, "category": "performance", "key": api_key})
    return parse_response(data)


def parse_response(data: dict) -> dict:
    lhr = data.get("lighthouseResult") or {}
    perf = (lhr.get("categories") or {}).get("performance") or {}
    if perf.get("score") is None:
        err = (lhr.get("runtimeError") or {}).get("message") or "Google returned no performance score for this page"
        raise PageSpeedError(err)
    score = round(perf["score"] * 100)
    audits = lhr.get("audits") or {}
    field_metrics = (data.get("loadingExperience") or {}).get("metrics") or {}

    metrics = {}
    for name, (field_key, lab_id) in SOURCES.items():
        lab = (audits.get(lab_id) or {}).get("numericValue") if lab_id else None
        fld = (field_metrics.get(field_key) or {}).get("percentile")
        if fld is not None and name == "cls":
            fld = fld / 100  # CrUX reports CLS multiplied by 100
        value, source = (fld, "field") if fld is not None else (lab, "lab")
        if value is None:
            continue
        metrics[name] = {"value": round(value, 3 if name == "cls" else 0), "rating": rate_metric(name, value),
                         "source": source}
        if source == "field" and lab is not None:
            metrics[name]["lab_value"] = round(lab, 3 if name == "cls" else 0)

    recs = []
    for ref in perf.get("auditRefs") or []:
        a = audits.get(ref.get("id")) or {}
        details = a.get("details") or {}
        if a.get("score") is None or a["score"] >= 0.9 or ref.get("group") not in ("load-opportunities", "diagnostics"):
            continue
        recs.append({"id": ref["id"], "title": a.get("title"), "detail": a.get("displayValue"),
                     "savings_ms": round(details.get("overallSavingsMs") or 0)})
    recs.sort(key=lambda r: r["savings_ms"], reverse=True)
    return {"score": score, "rating": rate_score(score), "metrics": metrics, "recommendations": recs[:10]}
