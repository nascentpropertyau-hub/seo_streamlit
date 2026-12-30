"""SEO score out of 100: start at 100 and take points off for each kind of problem.

A problem that appears on many pages is counted once, so a large site is not punished
just for having more pages. No score is given when the site could not be checked.
"""

POINTS = {"error": 15, "warning": 5, "recommendation": 1}   # High, Medium, Low

# Problems with our own tools or settings, not with the website being checked.
NOT_THE_SITES_FAULT = {"pagespeed_skipped", "pagespeed_failed", "crawl_skipped", "stage_failed"}

# Quick check: extras that cost 5 points when missing.
QUICK_EXTRAS = {"Social Media Meta Tags", "Google Analytics", "Favicon", "Structured Data", "Custom 404 Page"}


def _value(issue, name):
    return issue[name] if isinstance(issue, dict) else getattr(issue, name)


def audit_score(issues, reachable: bool = True) -> int | None:
    """Score for a saved audit. `issues` are Issue objects or dicts with `code` and `severity`."""
    if not reachable or any(_value(i, "code") == "stage_failed" for i in issues):
        return None
    worst: dict[str, int] = {}
    for issue in issues:
        code = _value(issue, "code")
        if code not in NOT_THE_SITES_FAULT:
            worst[code] = max(worst.get(code, 0), POINTS[_value(issue, "severity")])
    return max(0, 100 - sum(worst.values()))


def quick_score(report: dict) -> int:
    """Score for the one-page quick report made by simple_report.build_report."""
    lost = 0
    for section in ("title", "description"):
        rows = dict(report[section])
        if rows["Length"] == "0 characters":
            lost += POINTS["error"]
        elif not rows["Issue"].startswith("✅"):
            lost += POINTS["warning"]
    if report["missing_alt"]:
        lost += POINTS["warning"]
    for name, status, _ in report["checks"]:
        if name == "HTTPS / SSL" and status.startswith("❌"):
            lost += POINTS["error"]
        elif name == "Noindex Tag" and status.startswith("✅"):   # ✅ here means the tag IS present
            lost += POINTS["error"]
        elif name in QUICK_EXTRAS and status.startswith("❌"):
            lost += POINTS["warning"]
    return max(0, 100 - lost)


def site_health(scores) -> int | None:
    """Home page number: the average of the latest score of each website."""
    known = [s for s in scores if s is not None]
    return round(sum(known) / len(known)) if known else None


def band(score: int | None) -> str:
    if score is None:
        return "No score"
    return "Good" if score >= 80 else "Needs work" if score >= 50 else "Poor"
