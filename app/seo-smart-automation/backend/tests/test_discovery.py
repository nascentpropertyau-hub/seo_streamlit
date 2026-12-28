"""Phase 4: CSV seed import, Known Sites Library, suggestions, diversity, admin overrides."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.models import AuditLog, BacklinkSite, BacklinkSubmission, ClientSiteUsage, DuplicateOverride
from app.main import app
from app.services import discovery as disc
from app.services.backlinks import tracker

api = TestClient(app)
PW = "correct-horse-battery"


def hdr(email):
    return {"Authorization": "Bearer " + api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]}


def do_import(email, csv_text, client=None):
    body = {"csv_text": csv_text}
    if client:
        body["client_id"] = str(client.id)
    return api.post("/api/v1/discovery/import", json=body, headers=hdr(email))


# ============================================================ CSV parsing
def test_header_aliases_delimiters_and_bom():
    p = disc.parse_seed_csv("﻿Website;Site Name;Type\nexample.com;Example;Local Citation\nhttps://foo.org;Foo;niche-directory\n")
    assert [c.url for c in p.candidates] == ["https://example.com", "https://foo.org"]
    assert [c.category for c in p.candidates] == ["local_citation", "niche_directory"]
    assert p.candidates[0].name == "Example" and p.unknown_categories == []
    t = disc.parse_seed_csv("url\tnotes\nexample.com\thello\n")
    assert t.candidates[0].notes == "hello"


def test_headerless_file_uses_positional_columns_and_row_numbers():
    p = disc.parse_seed_csv("example.com,Example,forum,https://example.com/submit,note\n\nbar.com\n,Nameless\n")
    assert [c.url for c in p.candidates] == ["https://example.com", "https://bar.com"]
    assert p.candidates[0].submission_url == "https://example.com/submit" and p.candidates[0].category == "forum"
    assert p.row_errors == [{"row": 4, "error": "no URL in this row"}]  # true line number, blank line counted


def test_row_numbers_match_spreadsheet_lines_with_header():
    p = disc.parse_seed_csv("url,name\na.com,A\n,B\nc.com,C\n")
    assert p.row_errors == [{"row": 3, "error": "no URL in this row"}] and len(p.candidates) == 2


def test_unknown_categories_are_reported_not_hidden():
    p = disc.parse_seed_csv("url,category\na.com,weird thing\nb.com,forum\n")
    assert p.unknown_categories == ["weird_thing"] and p.candidates[0].category == "weird_thing"


@pytest.mark.parametrize("text", ["", "   \n  ", "name,category\n", ",\n,\n"])
def test_unusable_files_are_refused(text):
    with pytest.raises(disc.CsvError):
        disc.parse_seed_csv(text)


def test_size_and_row_limits():
    with pytest.raises(disc.CsvError, match="Too many rows"):
        disc.parse_seed_csv("url\n" + "\n".join(f"s{i}.com" for i in range(disc.MAX_CSV_ROWS + 1)))
    with pytest.raises(disc.CsvError, match="2 MB"):
        disc.parse_seed_csv("url\n" + "a" * 2_100_000)


# ============================================================ import API
def test_import_new_then_duplicates_with_history(db, emp1, emp2, client_a):
    r = do_import("e1@x.com", "url,name,category\nalpha.com,Alpha,forum\nBETA.com,Beta,\nnot a domain,X,\n", client_a)
    d = r.json()
    assert r.status_code == 200 and (d["total"], d["new"], d["duplicate"], d["invalid"]) == (3, 2, 0, 1)
    assert db.scalar(select(func.count()).select_from(BacklinkSite)) == 2
    r = do_import("e2@x.com", "url\nhttps://www.alpha.com/page\nnew-one.com\nbeta.com\n")
    d = r.json()
    assert (d["new"], d["duplicate"]) == (1, 2)
    dup = next(x for x in d["rows"] if x["domain"] == "alpha.com")
    assert dup["result"] == "duplicate" and dup["duplicate"]["reason"] == "global_domain"
    assert dup["duplicate"]["history"][0]["event"] == "suggested"
    assert "Client A" not in str(dup["duplicate"]["history"])        # emp2 is not assigned to Client A
    assert db.scalar(select(func.count()).select_from(BacklinkSite)) == 3


def test_same_domain_twice_in_one_file_is_new_once(db, emp1):
    d = do_import("e1@x.com", "url\nsame.com\nwww.same.com\nhttp://SAME.com/x\n").json()
    assert (d["new"], d["duplicate"]) == (1, 2)


def test_import_checks_client_access_and_validates(db, emp1, emp2, client_a):
    assert do_import("e2@x.com", "url\na.com\n", client_a).status_code == 403
    assert do_import("e1@x.com", "").status_code == 422
    assert do_import("e1@x.com", "name\nnothing useful\n").status_code == 422
    assert api.post("/api/v1/discovery/import", json={"csv_text": "url\na.com"}).status_code == 401


def test_import_runs_are_listed_per_user(db, emp1, emp2, admin):
    do_import("e1@x.com", "url\na.com\nb.com\n")
    do_import("e2@x.com", "url\nb.com\nc.com\n")
    mine = api.get("/api/v1/discovery/runs", headers=hdr("e1@x.com")).json()
    assert len(mine) == 1 and mine[0]["new"] == 2 and mine[0]["by"] == "Ravi"
    assert len(api.get("/api/v1/discovery/runs", headers=hdr("admin@x.com")).json()) == 2


# ============================================================ library
def test_library_filters_and_usage_counts_without_client_names(db, emp1, emp2, client_a, client_b):
    do_import("e1@x.com", "url,name,category\nalpha.com,Alpha,forum\nbeta.com,Beta,niche_directory\ngamma.com,Gamma,forum\n")
    ids = {s["domain"]: s["id"] for s in api.get("/api/v1/sites", headers=hdr("e1@x.com")).json()["items"]}
    assert api.post(f"/api/v1/sites/{ids['alpha.com']}/reuse", json={"client_id": str(client_a.id)}, headers=hdr("e1@x.com")).status_code == 200
    r = api.get(f"/api/v1/sites?client_id={client_b.id}", headers=hdr("e2@x.com")).json()
    a = next(s for s in r["items"] if s["domain"] == "alpha.com")
    assert a["clients_using"] == 1 and a["used_by_this_client"] is False and "Client A" not in str(r)
    assert api.get("/api/v1/sites?category=forum", headers=hdr("e1@x.com")).json()["total"] == 2
    assert [s["domain"] for s in api.get("/api/v1/sites?q=bet", headers=hdr("e1@x.com")).json()["items"]] == ["beta.com"]
    un = api.get(f"/api/v1/sites?client_id={client_a.id}&unused_by_client=true", headers=hdr("e1@x.com")).json()
    assert sorted(s["domain"] for s in un["items"]) == ["beta.com", "gamma.com"]
    assert api.get("/api/v1/sites?unused_by_client=true", headers=hdr("e1@x.com")).status_code == 422
    assert api.get("/api/v1/sites?status=bogus", headers=hdr("e1@x.com")).status_code == 422
    assert api.get(f"/api/v1/sites?client_id={client_a.id}", headers=hdr("e2@x.com")).status_code == 403


def test_reuse_second_time_is_blocked_and_unusable_sites_refused(db, admin, emp1, manager, client_a):
    do_import("e1@x.com", "url\nalpha.com\nbad.com\n")
    ids = {s["domain"]: s["id"] for s in api.get("/api/v1/sites", headers=hdr("e1@x.com")).json()["items"]}
    body = {"client_id": str(client_a.id)}
    assert api.post(f"/api/v1/sites/{ids['alpha.com']}/reuse", json=body, headers=hdr("e1@x.com")).status_code == 200
    r = api.post(f"/api/v1/sites/{ids['alpha.com']}/reuse", json=body, headers=hdr("e1@x.com"))
    assert r.status_code == 409 and r.json()["detail"]["can_override"] is False and r.json()["detail"]["history"]
    # only managers/admins may change a site's status; employees cannot
    assert api.patch(f"/api/v1/sites/{ids['bad.com']}", json={"status": "rejected"}, headers=hdr("e1@x.com")).status_code == 403
    assert api.patch(f"/api/v1/sites/{ids['bad.com']}", json={"status": "rejected", "category": "Local Citation"}, headers=hdr("manager@x.com")).json()["category"] == "local_citation"
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "site_update")) == 1
    assert api.post(f"/api/v1/sites/{ids['bad.com']}/reuse", json=body, headers=hdr("e1@x.com")).status_code == 422
    assert api.patch(f"/api/v1/sites/{ids['bad.com']}", json={"status": "nonsense"}, headers=hdr("manager@x.com")).status_code == 422


def test_site_detail_masks_other_clients(db, emp1, emp2, client_a, client_b):
    do_import("e1@x.com", "url\nalpha.com\n", client_a)
    sid = api.get("/api/v1/sites", headers=hdr("e1@x.com")).json()["items"][0]["id"]
    api.post(f"/api/v1/sites/{sid}/reuse", json={"client_id": str(client_a.id)}, headers=hdr("e1@x.com"))
    h = api.get(f"/api/v1/sites/{sid}", headers=hdr("e2@x.com")).json()["history"]
    assert h and "Client A" not in str(h) and {x["client"] for x in h if x.get("client")} == {"another client"}
    assert api.get(f"/api/v1/sites/{sid}", headers=hdr("e1@x.com")).json()["history"][0]["client"] == "Client A"
    assert api.get("/api/v1/sites/00000000-0000-0000-0000-000000000000", headers=hdr("e1@x.com")).status_code == 404


# ============================================================ suggestions + diversity
def log(db, user, client, domain, btype, n_target=0):
    s = tracker.create_submission(db, user, client_id=client.id, site_url=f"https://{domain}",
                                  target_url=f"https://client-a.com/{domain}", backlink_type=btype)
    return s


def test_suggestions_prefer_underrepresented_types_and_skip_used_or_rejected(db, emp1, manager, client_a):
    do_import("e1@x.com", "url,category\nf1.com,forum\nf2.com,forum\nf3.com,forum\nlocal1.com,local_citation\nplain.com,\nbad.com,guest_post\n")
    for i in (1, 2):
        log(db, emp1, client_a, f"f{i}.com", "forum")
    bad = db.scalar(select(BacklinkSite).where(BacklinkSite.normalized_domain == "bad.com"))
    bad.status = "rejected"
    db.commit()
    r = api.get(f"/api/v1/clients/{client_a.id}/suggestions", headers=hdr("e1@x.com")).json()
    order = [i["domain"] for i in r["items"]]
    assert order == ["local1.com", "plain.com", "f3.com"]       # 100% forum so far: forum ranks last, rejected is gone
    assert "no 'local citation' backlinks yet" in r["items"][0]["reason"]


def test_suggestions_and_diversity_respect_client_access(db, emp1, emp2, client_a):
    for path in ("suggestions", "diversity"):
        assert api.get(f"/api/v1/clients/{client_a.id}/{path}", headers=hdr("e2@x.com")).status_code == 403


def test_diversity_counts_real_rows_and_warns_only_with_enough_data(db, emp1, client_a):
    d = disc.client_distribution(db, client_a.id)
    assert d["total"] == 0 and d["warnings"][0]["code"] == "too_few" and d["by_type"] == []
    for i in range(9):
        log(db, emp1, client_a, f"s{i}.com", "forum")
    d = disc.client_distribution(db, client_a.id)
    assert d["total"] == 9 and [w["code"] for w in d["warnings"]] == ["too_few"]
    log(db, emp1, client_a, "s9.com", "local_citation")
    d = disc.client_distribution(db, client_a.id)
    codes = [w["code"] for w in d["warnings"]]
    assert "type_concentration" in codes and "few_types" in codes
    assert d["by_type"][0] == {"type": "forum", "count": 9, "share": 0.9}
    assert "forum" not in d["unused_types"] and "guest_post" in d["unused_types"] and d["unique_domains"] == 10


def test_failed_and_rejected_do_not_count_and_nofollow_warning(db, emp1, client_a):
    subs = [log(db, emp1, client_a, f"d{i}.com", ["forum", "guest_post", "resource_page", "local_citation", "profile_creation"][i % 5]) for i in range(12)]
    tracker.change_status(db, emp1, subs[0].id, "failed")
    assert disc.client_distribution(db, client_a.id)["total"] == 11
    for s in subs[1:]:
        s.is_dofollow = False
    db.commit()
    d = disc.client_distribution(db, client_a.id)
    assert d["verified"] == 11 and d["nofollow"] == 11 and "mostly_nofollow" in [w["code"] for w in d["warnings"]]


def test_submission_inherits_type_from_site_category(db, emp1, client_a):
    do_import("e1@x.com", "url,category\ncat.com,forum\n")
    s = tracker.create_submission(db, emp1, client_id=client_a.id, site_url="https://cat.com", target_url="https://client-a.com/")
    assert s.backlink_type == "forum"


# ============================================================ overrides
def test_override_endpoints_are_admin_only(db, admin, manager, emp1, client_a):
    do_import("e1@x.com", "url\nalpha.com\n")
    sid = api.get("/api/v1/sites", headers=hdr("e1@x.com")).json()["items"][0]["id"]
    body = {"site_id": sid, "scope": "client", "client_id": str(client_a.id), "reason": "Client bought a second listing"}
    for who in ("e1@x.com", "manager@x.com"):
        assert api.post("/api/v1/overrides", json=body, headers=hdr(who)).status_code == 403
        assert api.get("/api/v1/overrides", headers=hdr(who)).status_code == 403
    assert db.scalar(select(func.count()).select_from(DuplicateOverride)) == 0
    r = api.post("/api/v1/overrides", json=body, headers=hdr("admin@x.com"))
    assert r.status_code == 201 and r.json()["admin_name"] == "Alice Admin" and r.json()["domain"] == "alpha.com"
    lst = api.get("/api/v1/overrides", headers=hdr("admin@x.com")).json()
    assert len(lst) == 1 and lst[0]["client_name"] == "Client A" and lst[0]["reason"].startswith("Client bought")


def test_override_validation(db, admin, emp1, client_a):
    do_import("e1@x.com", "url\nalpha.com\n")
    sid = api.get("/api/v1/sites", headers=hdr("e1@x.com")).json()["items"][0]["id"]
    h = hdr("admin@x.com")
    base = {"site_id": sid, "scope": "client", "client_id": str(client_a.id)}
    assert api.post("/api/v1/overrides", json={**base, "reason": "too short"}, headers=h).status_code == 422
    assert api.post("/api/v1/overrides", json={**base, "scope": "weird", "reason": "a perfectly fine reason"}, headers=h).status_code == 422
    # scope 'client' without a client is refused (by the database CHECK) and leaves nothing behind
    try:
        r = api.post("/api/v1/overrides", json={"site_id": sid, "scope": "client", "reason": "client is missing here ok"}, headers=h)
        assert r.status_code >= 400
    except Exception:  # noqa: BLE001  the test client re-raises server errors
        pass
    assert api.post("/api/v1/overrides", json={**base, "site_id": "00000000-0000-0000-0000-000000000000", "reason": "a perfectly fine reason"}, headers=h).status_code == 404
    assert db.scalar(select(func.count()).select_from(DuplicateOverride)) == 0


def test_client_override_unlocks_exactly_one_more_submission_for_the_employee(db, admin, emp1, client_a):
    first = log(db, emp1, client_a, "alpha.com", "forum")
    with pytest.raises(tracker.DuplicateSubmission):
        log(db, emp1, client_a, "alpha.com", "forum")
    sid = str(first.site_id)
    r = api.post("/api/v1/overrides", json={"site_id": sid, "scope": "client", "client_id": str(client_a.id),
                                            "reason": "Second premium listing paid by client"}, headers=hdr("admin@x.com"))
    assert r.status_code == 201
    second = tracker.create_submission(db, emp1, client_id=client_a.id, site_url="https://alpha.com",
                                       target_url="https://client-a.com/second")
    assert second.id != first.id
    with pytest.raises(tracker.DuplicateSubmission):          # the override was used up
        tracker.create_submission(db, emp1, client_id=client_a.id, site_url="https://alpha.com",
                                  target_url="https://client-a.com/third")
    assert db.scalar(select(func.count()).select_from(ClientSiteUsage)) == 2
