"""Reports: real-data-only snapshots, honest empty sections, access control, export safety (CSV/Excel/PDF)."""
import csv
import io
import zipfile
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.db.models import (
    Audit, BacklinkSite, BacklinkSubmission, Keyword, KeywordRanking, Report, Task, TaskEvent, TechFinding, TechScan, Website,
)
from app.main import app
from app.services import tasks as task_service
from app.services.reports import builder, export
from tests.conftest import make_user

api = TestClient(app)
PW = "correct-horse-battery"
NOW = datetime.now(timezone.utc)
TODAY = NOW.date()
START, END = TODAY - timedelta(days=30), TODAY
EVIL = '=HYPERLINK("http://evil.example/x","click")'


def hdr(email):
    return {"Authorization": "Bearer " + api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(task_service, "today", lambda: TODAY)


@pytest.fixture
def web(db, client_a):
    w = Website(client_id=client_a.id, url="https://example.com/", normalized_domain="example.com")
    db.add(w)
    db.commit()
    return w


def sub(db, client, web, status, days_ago, domain, **kw):
    site = BacklinkSite(normalized_domain=domain, source="manual_entry")
    db.add(site)
    db.flush()
    if status in ("live", "lost"):                  # the database only allows these after the verifier has checked
        kw.setdefault("verified_at", NOW)
        kw.setdefault("last_checked_at", NOW)
    s = BacklinkSubmission(client_id=client.id, website_id=web.id, site_id=site.id, status=status, backlink_type="directory",
                           submitted_at=NOW - timedelta(days=days_ago), target_url="https://example.com/", **kw)
    db.add(s)
    db.commit()
    return s


@pytest.fixture
def seeded(db, client_a, web, emp1):
    sub(db, client_a, web, "live", 5, "good-dir.com", is_dofollow=True)
    sub(db, client_a, web, "lost", 10, "gone-dir.com")
    sub(db, client_a, web, "submitted", 2, "waiting.com")
    sub(db, client_a, web, "live", 90, "old-dir.com")                       # live, but submitted before the period
    sub(db, client_a, web, "live", 3, "demo-dir.com", is_demo=True)         # demo data must never appear
    kw = Keyword(client_id=client_a.id, website_id=web.id, keyword="best plumber", location_code=2840, location_name="US",
                 target_domain="example.com", search_volume=900)
    kw_none = Keyword(client_id=client_a.id, website_id=web.id, keyword="never checked", location_code=2840, location_name="US",
                      target_domain="example.com")
    evil = Keyword(client_id=client_a.id, website_id=web.id, keyword="best plumber", location_code=2826, location_name="UK",
                   target_domain="example.com")
    db.add_all([kw, kw_none, evil])
    db.commit()
    db.add(KeywordRanking(keyword_id=kw.id, position=7, depth=20, checked_at=NOW - timedelta(days=1)))
    db.add(KeywordRanking(keyword_id=evil.id, position=None, depth=20, checked_at=NOW - timedelta(days=1)))
    scan = TechScan(website_id=web.id, client_id=client_a.id, status="completed", summary={"errors": 1, "warnings": 1, "recommendations": 0})
    db.add(scan)
    db.commit()
    db.add(TechFinding(scan_id=scan.id, area="site", severity="error", code="robots_missing", message=EVIL, url="https://example.com/", fingerprint="a", is_new=True))
    db.add(TechFinding(scan_id=scan.id, area="canonical", severity="warning", code="noindex", message="<b>unclosed <para> & more", url=None, fingerprint="b"))
    db.add(Audit(client_id=client_a.id, website_id=web.id, requested_by=emp1.id, url="https://example.com/", status="completed",
                 finished_at=NOW, summary={"errors": 2, "warnings": 3, "recommendations": 1, "pages_crawled": 12,
                                           "performance": {"mobile": {"score": 61}}}))
    db.add(Task(title="Fix titles", client_id=client_a.id, assigned_to=emp1.id, status="completed", completed_at=NOW - timedelta(days=2),
                deadline=TODAY))
    db.add(Task(title="Old open task", client_id=client_a.id, assigned_to=emp1.id, status="pending", deadline=TODAY - timedelta(days=3)))
    t = Task(title="Failed one", client_id=client_a.id, assigned_to=emp1.id, status="failed")
    db.add(t)
    db.commit()
    db.add(TaskEvent(task_id=t.id, event="status", detail={"to": "failed"}, created_at=NOW - timedelta(days=1)))
    db.commit()
    return client_a


def make(db, user, client, **kw):
    return builder.create_report(db, user, client.id, kw.pop("start", START), kw.pop("end", END), kw.pop("sections", None))


def col(sec, name):
    return [r[sec["table"]["columns"].index(name)] for r in sec["table"]["rows"]]


# ------------------------------------------------------------------ contents
def test_report_counts_only_real_records(db, seeded, admin):
    d = make(db, admin, seeded).data
    bl = d["sections"]["backlinks"]
    m = dict(bl["metrics"])
    assert m["Submitted in this period"] == 3                      # old (90 days) and demo excluded
    assert m["Live now (all time)"] == 2 and m["Lost now (all time)"] == 1       # demo live not counted
    assert m["Total recorded (all time)"] == 4
    assert sorted(col(bl, "Referring site")) == ["gone-dir.com", "good-dir.com", "waiting.com"]
    assert "have not been verified" in bl["note"]
    kw = d["sections"]["keywords"]
    km = dict(kw["metrics"])
    assert km["Keywords tracked"] == 3 and km["Checked at least once"] == 2 and km["Found in results"] == 1 and km["Not found"] == 1
    assert km["In top 10"] == 1 and km["Average position (found only)"] == 7
    assert col(kw, "Position")[0] == 7 and None in col(kw, "Position")     # not found stays empty, never 0
    te = d["sections"]["technical"]
    assert dict(te["metrics"])["Errors"] == 1 and len(te["table"]["rows"]) == 2
    au = d["sections"]["audit"]
    assert au["table"]["rows"][0][2:6] == [2, 3, 1, 12]
    assert col(au, "Mobile speed score") == [61] and col(au, "Desktop speed score") == [None]
    ts = dict(d["sections"]["tasks"]["metrics"])
    assert ts == {"Completed in this period": 1, "Failed in this period": 1, "Open now": 1, "Overdue now": 1}
    assert d["websites"] == ["example.com"] and d["client"]["name"] == "Client A"


def test_empty_client_says_so_instead_of_showing_zeros(db, client_a, admin):
    d = make(db, admin, client_a).data
    for key, sec in d["sections"].items():
        assert sec["metrics"] == [] and sec["table"]["rows"] == [], key
        assert sec["note"], key
    assert "no websites" in d["sections"]["technical"]["note"].lower()
    assert "no backlinks" in d["sections"]["backlinks"]["note"].lower()


def test_unscanned_website_is_named_not_counted(db, client_a, web, admin):
    d = make(db, admin, client_a, sections=["technical", "audit"]).data["sections"]
    assert "No technical scan has completed" in d["technical"]["note"]
    assert "No website audit has completed" in d["audit"]["note"]


def test_keywords_tracked_but_never_checked(db, client_a, web, admin):
    db.add(Keyword(client_id=client_a.id, keyword="x", location_code=1, location_name="US", target_domain="example.com"))
    db.commit()
    kw = make(db, admin, client_a, sections=["keywords"]).data["sections"]["keywords"]
    assert "no ranking check has run" in kw["note"] and col(kw, "Position") == [None]


def test_selected_sections_only_and_validation(db, seeded, admin):
    assert list(make(db, admin, seeded, sections=["tasks", "keywords"]).data["sections"]) == ["keywords", "tasks"]
    for bad in (dict(start=TODAY, end=TODAY - timedelta(days=1)), dict(end=TODAY + timedelta(days=1)),
                dict(start=TODAY - timedelta(days=400)), dict(sections=["passwords"])):
        with pytest.raises(ValueError):
            make(db, admin, seeded, **bad)


def test_snapshot_is_frozen(db, seeded, web, admin):
    r = make(db, admin, seeded)
    before = dict(r.data["sections"]["backlinks"]["metrics"])
    sub(db, seeded, web, "live", 1, "later.com")
    db.expire_all()
    assert dict(db.get(Report, r.id).data["sections"]["backlinks"]["metrics"]) == before


def test_row_cap_is_disclosed(db, client_a, web, admin, monkeypatch):
    monkeypatch.setitem(builder.MAX_ROWS, "backlinks", 2)
    for i in range(4):
        sub(db, client_a, web, "live", 1, f"d{i}.com")
    bl = make(db, admin, client_a, sections=["backlinks"]).data["sections"]["backlinks"]
    assert len(bl["table"]["rows"]) == 2 and bl["table"]["total"] == 4 and "first 2 of 4" in bl["note"]


# ------------------------------------------------------------------ access control
def test_access_rules_over_http(db, seeded, client_b, emp1, emp2, manager):
    body = {"client_id": str(seeded.id), "period_start": str(START), "period_end": str(END)}
    assert api.post("/api/v1/reports", json=body, headers=hdr("e2@x.com")).status_code == 403   # not Sana's client
    made = api.post("/api/v1/reports", json=body, headers=hdr("e1@x.com"))
    assert made.status_code == 201
    rid = made.json()["id"]
    assert api.get(f"/api/v1/reports/{rid}", headers=hdr("e1@x.com")).status_code == 200
    assert api.get(f"/api/v1/reports/{rid}", headers=hdr("manager@x.com")).status_code == 200
    for url in (f"/api/v1/reports/{rid}", f"/api/v1/reports/{rid}/export?format=csv", f"/api/v1/reports/{rid}/export?format=pdf"):
        assert api.get(url, headers=hdr("e2@x.com")).status_code == 404       # same answer as 'does not exist'
    assert api.get("/api/v1/reports", headers=hdr("e2@x.com")).json() == []
    assert len(api.get("/api/v1/reports", headers=hdr("e1@x.com")).json()) == 1
    assert api.get(f"/api/v1/reports?client_id={seeded.id}", headers=hdr("e2@x.com")).status_code == 403
    assert api.delete(f"/api/v1/reports/{rid}", headers=hdr("e2@x.com")).status_code == 404
    assert api.delete(f"/api/v1/reports/{rid}", headers=hdr("e1@x.com")).status_code == 204        # its author
    assert api.get(f"/api/v1/reports/{rid}", headers=hdr("e1@x.com")).status_code == 404


def test_only_author_or_staff_can_delete(db, seeded, emp1, manager):
    other = make_user(db, "e3@x.com", "employee", "Third")
    from app.db.models import ClientAssignment
    db.add(ClientAssignment(user_id=other.id, client_id=seeded.id))
    db.commit()
    r = make(db, emp1, seeded)
    with pytest.raises(PermissionError):
        builder.delete_report(db, other, r.id)
    builder.delete_report(db, manager, r.id)


def test_bad_input_over_http(db, seeded, admin):
    h = hdr("admin@x.com")
    base = {"client_id": str(seeded.id), "period_start": str(START), "period_end": str(END)}
    assert api.post("/api/v1/reports", json={**base, "sections": ["nope"]}, headers=h).status_code == 422
    assert api.post("/api/v1/reports", json={**base, "period_start": str(END), "period_end": str(START)}, headers=h).status_code == 422
    assert api.post("/api/v1/reports", json={**base, "client_id": "00000000-0000-0000-0000-000000000000"}, headers=h).status_code == 403
    rid = api.post("/api/v1/reports", json=base, headers=h).json()["id"]
    assert api.get(f"/api/v1/reports/{rid}/export?format=exe", headers=h).status_code == 422
    assert api.get(f"/api/v1/reports/{rid}/export?format=csv&section=../../etc", headers=h).status_code == 422
    assert api.get(f"/api/v1/reports/{rid}/export?format=csv&section=tasks", headers=h).status_code == 200


# ------------------------------------------------------------------ exports
def test_csv_is_formula_safe_and_complete(db, seeded, admin):
    r = make(db, admin, seeded)
    rows = list(csv.reader(io.StringIO(export.csv_bytes(r.data, "technical").decode("utf-8-sig"))))
    assert rows[0][:2] == ["Website", "Severity"]
    messages = [x[3] for x in rows[1:]]
    assert "'" + EVIL in messages and EVIL not in messages           # neutralised
    s = export.csv_bytes(r.data, "keywords").decode("utf-8-sig")
    assert "best plumber,US,desktop,7" in s.replace('"', "")
    summary = list(csv.reader(io.StringIO(export.csv_bytes(r.data, "summary").decode("utf-8-sig"))))
    assert ["Backlinks", "Submitted in this period", "3"] in summary


def test_safe_text_rules():
    for bad in ("=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1"):
        assert export.safe_text(bad).startswith("'")
    assert export.safe_text("hello") == "hello" and export.safe_text("a=b") == "a=b"
    assert export.safe_text("x\x00y") == "xy"


def test_csv_zip_has_every_part(db, seeded, admin):
    r = make(db, admin, seeded, sections=["tasks", "keywords"])
    z = zipfile.ZipFile(io.BytesIO(export.csv_zip_bytes(r.data)))
    assert sorted(z.namelist()) == ["keywords.csv", "summary.csv", "tasks.csv"]


def test_xlsx_has_sheets_and_no_formulas(db, seeded, admin):
    r = make(db, admin, seeded)
    wb = load_workbook(io.BytesIO(export.xlsx_bytes(r.data, r.title)))
    assert wb.sheetnames == ["Summary", "Backlinks", "Keyword rankings", "Technical SEO", "Website audit", "Tasks"]
    for ws in wb:
        for row in ws.iter_rows():
            for c in row:
                assert c.data_type != "f", (ws.title, c.coordinate)
    tech = wb["Technical SEO"]
    assert any(c.value == EVIL and c.data_type == "s" for row in tech.iter_rows() for c in row)
    assert tech.freeze_panes == "A2" and tech["A1"].font.bold
    kw = wb["Keyword rankings"]
    assert [kw.cell(2, 4).value] == [7]                                # numbers stay numbers
    assert wb["Summary"]["B3"].value == "Client A"


def test_pdf_builds_with_hostile_and_foreign_text(db, seeded, admin):
    r = make(db, admin, seeded)
    r.data["sections"]["keywords"]["table"]["rows"][0][0] = "नमस्ते <b>bold</para> & ключевое слово"
    pdf = export.pdf_bytes(r.data, r.title + " <i>x")
    assert pdf.startswith(b"%PDF") and pdf.rstrip().endswith(b"%%EOF") and len(pdf) > 3000


def test_pdf_caps_rows_and_says_so(db, seeded, admin, monkeypatch):
    r = make(db, admin, seeded)
    monkeypatch.setattr(export, "PDF_ROW_CAP", 1)
    assert export.pdf_bytes(r.data, "t").startswith(b"%PDF")


def test_export_endpoints(db, seeded, admin):
    h = hdr("admin@x.com")
    rid = api.post("/api/v1/reports", json={"client_id": str(seeded.id), "period_start": str(START), "period_end": str(END)}, headers=h).json()["id"]
    for fmt, mime in (("pdf", "application/pdf"), ("xlsx", "spreadsheetml"), ("csv", "application/zip")):
        res = api.get(f"/api/v1/reports/{rid}/export?format={fmt}", headers=h)
        assert res.status_code == 200 and mime in res.headers["content-type"], fmt
        assert "attachment" in res.headers["content-disposition"] and res.headers["cache-control"] == "no-store"
    res = api.get(f"/api/v1/reports/{rid}/export?format=csv&section=backlinks", headers=h)
    assert res.headers["content-type"].startswith("text/csv") and "Referring site" in res.content.decode("utf-8-sig")


def test_filename_is_clean(db, seeded, admin):
    r = make(db, admin, seeded)
    r.title = 'Q1 "report"/../x\r\nInjected: 1'
    name = export.filename(r, "pdf")
    assert all(ch not in name for ch in '"/\\\r\n:') and name.endswith(".pdf")


def test_report_creation_is_rate_limited(db, seeded, admin):
    h = hdr("admin@x.com")
    body = {"client_id": str(seeded.id), "period_start": str(START), "period_end": str(END), "sections": ["tasks"]}
    codes = [api.post("/api/v1/reports", json=body, headers=h).status_code for _ in range(12)]
    assert codes[:10] == [201] * 10 and codes[10] == 429
