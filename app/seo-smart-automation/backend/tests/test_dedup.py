"""Section H tests: global + client-level duplicates, overrides, DB-level enforcement, concurrency."""
from datetime import datetime, timezone
import threading
import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.models import (
    BacklinkSite, BacklinkSubmission, ClientSiteUsage, DuplicateOverride, SubmissionPage, Suggestion, User,
)
from app.db.session import SessionLocal
from app.services.dedup_service import (
    Candidate, override_duplicate, register_discovery, reuse_for_client,
)
from tests.conftest import make_user


def discover(db, user, urls, client=None):
    return register_discovery(db, user, [Candidate(url=u) for u in urls], client_id=client.id if client else None)


# ------------------------------------------------------------- global level
def test_new_site_is_saved_with_history(db, emp1, client_a):
    r = discover(db, emp1, ["https://www.Example.com/"], client_a)
    assert (r.new_count, r.duplicate_count) == (1, 0)
    site = db.scalar(select(BacklinkSite))
    assert site.normalized_domain == "example.com" and site.first_suggested_to == emp1.id
    s = db.scalar(select(Suggestion))
    assert s.kind == "discovery" and s.suggested_to == emp1.id and s.client_id == client_a.id


@pytest.mark.parametrize("variant", ["example.com", "www.example.com", "http://example.com", "https://example.com/x?y=1"])
def test_same_site_never_suggested_to_another_employee(db, emp1, emp2, client_a, client_b, variant):
    discover(db, emp1, ["https://example.com"], client_a)
    r = discover(db, emp2, [variant], client_b)
    assert r.new_count == 0 and r.duplicate_count == 1
    assert r.outcomes[0].duplicate.reason == "global_domain"
    assert db.scalar(select(func.count()).select_from(BacklinkSite)) == 1


def test_duplicates_inside_one_batch(db, emp1):
    r = discover(db, emp1, ["a.com", "https://www.a.com", "b.com"])
    assert (r.new_count, r.duplicate_count) == (2, 1)


def test_invalid_urls_reported_not_saved(db, emp1):
    r = discover(db, emp1, ["localhost", "", "http://10.0.0.1", "ok.com"])
    assert (r.new_count, r.invalid_count) == (1, 3)


def test_submission_url_duplicate(db, emp1, emp2):
    register_discovery(db, emp1, [Candidate(url="dir.com", submission_url="https://dir.com/add?utm_source=z")])
    r = register_discovery(db, emp2, [Candidate(url="dir.com", submission_url="http://www.dir.com/add/")])
    assert r.outcomes[0].duplicate.reason == "submission_url"
    assert db.scalar(select(func.count()).select_from(SubmissionPage)) == 1


def test_submission_url_on_other_domain_is_invalid(db, emp1):
    r = register_discovery(db, emp1, [Candidate(url="dir.com", submission_url="https://evil.com/add")])
    assert r.invalid_count == 1 and db.scalar(select(func.count()).select_from(BacklinkSite)) == 0


def test_discovery_run_history(db, emp1):
    r = discover(db, emp1, ["a.com", "a.com", "b.com"])
    from app.db.models import DiscoveryRun
    run = db.get(DiscoveryRun, r.run_id)
    assert (run.found_count, run.new_count, run.duplicate_count) == (3, 2, 1)


# ------------------------------------------------------------ client level
def test_reuse_for_other_client_then_blocked_for_same_client(db, emp1, emp2, client_a, client_b):
    discover(db, emp1, ["shared.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    assert reuse_for_client(db, emp2, site.id, client_b.id).result == "new"      # different client: allowed
    again = reuse_for_client(db, emp2, site.id, client_b.id)                     # same client: blocked
    assert again.result == "duplicate" and again.duplicate.reason == "client_usage"
    assert again.duplicate.used_for_this_client is True


def test_duplicate_shows_client_names_to_manager_but_masks_for_employee(db, emp1, emp2, manager, client_a, client_b):
    discover(db, emp1, ["shared.com"], client_a)           # suggested for Client A (emp1 is assigned)
    as_manager = discover(db, manager, ["shared.com"])
    clients_seen = {e["client"] for e in as_manager.outcomes[0].duplicate.history if e["client"]}
    assert clients_seen == {"Client A"}
    as_emp2 = discover(db, emp2, ["shared.com"], client_b)  # emp2 is NOT assigned to Client A
    seen = {e["client"] for e in as_emp2.outcomes[0].duplicate.history if e["client"]}
    assert seen == {"another client"}
    assert any(e["by"] == "Ravi" for e in as_emp2.outcomes[0].duplicate.history)


def test_history_includes_submissions(db, emp1, emp2, manager, client_a):
    discover(db, emp1, ["shared.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    db.add(BacklinkSubmission(client_id=client_a.id, site_id=site.id, status="live", verified_at=datetime.now(timezone.utc)))
    db.commit()
    hist = discover(db, manager, ["shared.com"]).outcomes[0].duplicate.history
    assert any(e["event"] == "submission" and e["status"] == "live" for e in hist)


def test_employee_cannot_reuse_for_unassigned_client(db, emp1, client_a, client_b):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    with pytest.raises(PermissionError):
        reuse_for_client(db, emp1, site.id, client_b.id)


def test_rejected_site_cannot_be_reused(db, emp1, emp2, client_a, client_b):
    discover(db, emp1, ["bad.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    site.status = "rejected"
    db.commit()
    assert reuse_for_client(db, emp2, site.id, client_b.id).result == "invalid"


# --------------------------------------------------------------- overrides
def test_non_admin_cannot_override(db, emp1, manager, client_a):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    for u in (emp1, manager):
        with pytest.raises(PermissionError):
            override_duplicate(db, u, site.id, "global", "a long enough reason here", client_a.id)


def test_override_requires_reason(db, admin, emp1, client_a):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    with pytest.raises(ValueError):
        override_duplicate(db, admin, site.id, "global", "too short", client_a.id)


def test_global_override_allows_one_more_suggestion(db, admin, emp1, emp2, client_a, client_b):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    ov = override_duplicate(db, admin, site.id, "global", "Client B explicitly asked for this site", client_b.id, emp2.id)
    assert ov.admin_name == "Alice Admin" and ov.created_at is not None
    sug = db.scalars(select(Suggestion).where(Suggestion.kind == "override")).one()
    assert sug.suggested_to == emp2.id and sug.override_id == ov.id


def test_client_override_allows_second_use_for_same_client(db, admin, emp1, emp2, client_a, client_b):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    reuse_for_client(db, emp2, site.id, client_b.id)
    assert reuse_for_client(db, emp2, site.id, client_b.id).result == "duplicate"
    override_duplicate(db, admin, site.id, "client", "Second campaign for Client B needs it", client_b.id)
    assert db.scalar(select(func.count()).select_from(ClientSiteUsage).where(ClientSiteUsage.client_id == client_b.id)) == 2


def test_override_history_is_complete(db, admin, emp1, client_a):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    override_duplicate(db, admin, site.id, "both", "approved by the account director", client_a.id)
    override_duplicate(db, admin, site.id, "global", "second approved reason here", client_a.id)
    assert db.scalar(select(func.count()).select_from(DuplicateOverride)) == 2


# ---------------------------------- the DATABASE refuses what the app would not do
def _expect_db_error(db, fn):
    with pytest.raises((IntegrityError, DBAPIError)):
        fn()
        db.commit()
    db.rollback()


def test_db_blocks_duplicate_domain_even_if_app_is_bypassed(db):
    db.add(BacklinkSite(normalized_domain="raw.com", source="t"))
    db.commit()
    _expect_db_error(db, lambda: db.add(BacklinkSite(normalized_domain="raw.com", source="t")))


@pytest.mark.parametrize("bad", ["WWW.raw.com", "www.raw.com", "https://raw.com", "raw.com/path", "Raw.com"])
def test_db_rejects_non_normalized_domains(db, bad):
    _expect_db_error(db, lambda: db.add(BacklinkSite(normalized_domain=bad, source="t")))


def test_db_blocks_second_discovery_suggestion(db, emp1, emp2):
    discover(db, emp1, ["x.com"])
    site = db.scalar(select(BacklinkSite))
    _expect_db_error(db, lambda: db.add(Suggestion(site_id=site.id, suggested_to=emp2.id, kind="discovery")))


def test_db_blocks_override_suggestion_without_override(db, emp1):
    discover(db, emp1, ["x.com"])
    site = db.scalar(select(BacklinkSite))
    fake = uuid.uuid4()
    _expect_db_error(db, lambda: db.add(Suggestion(site_id=site.id, suggested_to=emp1.id, kind="override", override_id=fake)))


def test_db_blocks_non_admin_override_insert(db, emp1, manager, client_a):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    for u in (emp1, manager):
        _expect_db_error(db, lambda u=u: db.add(DuplicateOverride(
            scope="global", site_id=site.id, reason="a perfectly long reason", admin_id=u.id, admin_name="Fake Admin")))


def test_db_never_stores_a_spoofed_admin_name(db, admin, emp1):
    """PostgreSQL overwrites the name with the real one; SQLite rejects the insert. Either way no fake name is stored."""
    discover(db, emp1, ["x.com"])
    site = db.scalar(select(BacklinkSite))
    ov = DuplicateOverride(scope="global", site_id=site.id, reason="a perfectly long reason", admin_id=admin.id, admin_name="Spoofed")
    db.add(ov)
    try:
        db.commit()
    except (IntegrityError, DBAPIError):
        db.rollback()
    names = db.scalars(select(DuplicateOverride.admin_name)).all()
    assert "Spoofed" not in names


def test_db_override_and_suggestion_history_are_append_only(db, admin, emp1, client_a):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    override_duplicate(db, admin, site.id, "global", "a perfectly long reason", client_a.id)
    for table, col in (("duplicate_overrides", "reason"), ("suggestions", "kind")):
        for stmt in (f"UPDATE {table} SET {col} = {col}", f"DELETE FROM {table}"):
            with pytest.raises(DBAPIError):
                db.execute(text(stmt))
                db.commit()
            db.rollback()


def test_db_override_is_single_use(db, admin, emp1, client_a):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    ov = override_duplicate(db, admin, site.id, "global", "a perfectly long reason", client_a.id)
    _expect_db_error(db, lambda: db.add(Suggestion(site_id=site.id, suggested_to=emp1.id, client_id=client_a.id,
                                                    kind="override", override_id=ov.id)))


def test_db_override_must_match_site_and_scope(db, admin, emp1, client_a):
    discover(db, emp1, ["x.com", "y.com"], client_a)
    x, y = db.scalars(select(BacklinkSite).order_by(BacklinkSite.normalized_domain)).all()
    ov = override_duplicate(db, admin, x.id, "global", "a perfectly long reason", client_a.id)
    # a global-scope override cannot unlock a client usage, and cannot be used for another site
    _expect_db_error(db, lambda: db.add(ClientSiteUsage(client_id=client_a.id, site_id=x.id, override_id=ov.id, created_by=emp1.id)))
    _expect_db_error(db, lambda: db.add(Suggestion(site_id=y.id, suggested_to=emp1.id, kind="override", override_id=ov.id)))


def test_db_blocks_second_normal_usage_for_client(db, emp1, client_a):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    db.add(ClientSiteUsage(client_id=client_a.id, site_id=site.id, created_by=emp1.id))
    db.commit()
    _expect_db_error(db, lambda: db.add(ClientSiteUsage(client_id=client_a.id, site_id=site.id, created_by=emp1.id)))


# --------------------------------------------------------------- concurrency
def test_concurrent_employees_never_get_the_same_site(db, client_a):
    """20 employees run discovery at the same moment on overlapping lists.
    Every domain must be 'new' for exactly ONE of them."""
    users = [make_user(db, f"c{i}@x.com") for i in range(20)]
    domains = [f"site{i}.com" for i in range(15)]
    results, errors, barrier = {}, [], threading.Barrier(len(users))

    def worker(u):
        try:
            barrier.wait()  # start together, BEFORE taking a pooled connection
            with SessionLocal() as s:
                me = s.get(User, u.id)
                variants = [d if i % 2 else f"https://www.{d}/" for i, d in enumerate(domains)]
                results[u.id] = register_discovery(s, me, [Candidate(url=v) for v in variants])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(u,)) for u in users]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert not errors, errors

    winners = {}
    for r in results.values():
        for o in r.outcomes:
            if o.result == "new":
                winners.setdefault(o.normalized_domain, 0)
                winners[o.normalized_domain] += 1
    assert sorted(winners) == sorted(domains) and set(winners.values()) == {1}
    assert sum(r.new_count for r in results.values()) == len(domains)
    assert db.scalar(select(func.count()).select_from(BacklinkSite)) == len(domains)
    assert db.scalar(select(func.count()).select_from(Suggestion).where(Suggestion.kind == "discovery")) == len(domains)


def test_concurrent_reuse_for_same_client_only_once(db, emp1, client_a, client_b):
    discover(db, emp1, ["x.com"], client_a)
    site = db.scalar(select(BacklinkSite))
    users = [make_user(db, f"r{i}@x.com", "manager") for i in range(10)]
    outcomes, barrier = [], threading.Barrier(10)

    def worker(u):
        barrier.wait()
        with SessionLocal() as s:
            me = s.get(User, u.id)
            outcomes.append(reuse_for_client(s, me, site.id, client_b.id).result)

    ts = [threading.Thread(target=worker, args=(u,)) for u in users]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert sorted(outcomes) == ["duplicate"] * 9 + ["new"]
