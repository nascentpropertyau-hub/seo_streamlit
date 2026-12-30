from app.services.audit.score import audit_score, band, quick_score, site_health


def issue(code, severity):
    return {"code": code, "severity": severity}


def report(title_len=45, desc_len=140, missing_alt=(), checks=()):
    def rows(n, low, high):
        return [("Length", f"{n} characters"), ("Issue", "✅ Looks Good" if low <= n <= high else "❌ problem")]
    return {"title": rows(title_len, 30, 60), "description": rows(desc_len, 120, 160),
            "missing_alt": list(missing_alt), "checks": list(checks)}


def test_points_by_severity():
    found = [issue("a", "error"), issue("b", "warning"), issue("c", "warning"), issue("d", "recommendation")]
    assert audit_score(found) == 74


def test_repeated_problem_counts_once():
    assert audit_score([issue("missing_alt", "warning")] * 40) == 95


def test_tool_problems_are_ignored_and_floor_is_zero():
    assert audit_score([issue("pagespeed_skipped", "recommendation")]) == 100
    assert audit_score([issue(str(n), "error") for n in range(9)]) == 0


def test_no_score_when_site_not_checked():
    assert audit_score([], reachable=False) is None
    assert audit_score([issue("stage_failed", "error")]) is None


def test_quick_score():
    assert quick_score(report()) == 100
    assert quick_score(report(title_len=0, desc_len=200, missing_alt=["x.png"])) == 75
    checks = [("Noindex Tag", "✅ Present", ""), ("Nofollow Tag", "❌ Not Present", ""), ("Favicon", "❌ Missing", "")]
    assert quick_score(report(checks=checks)) == 80


def test_site_health_and_band():
    assert site_health([80, 70, None]) == 75
    assert site_health([None]) is None
    assert [band(s) for s in (80, 79, 49, None)] == ["Good", "Needs work", "Poor", "No score"]
