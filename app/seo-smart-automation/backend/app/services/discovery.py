"""Phase 4: CSV seed import, Known Sites Library queries, suggestions and the diversity engine.

Nothing here invents sites or metrics. Every site comes from a CSV the team uploaded (or was logged
by hand); suggestions only re-rank what the library already knows, and diversity numbers are counted
from real submission rows.
"""
import csv
import io
import re
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import BACKLINK_TYPES, BacklinkSite, BacklinkSubmission, ClientSiteUsage
from app.services.dedup_service import NON_REUSABLE_STATUSES, Candidate

MAX_CSV_BYTES = 2_000_000
MAX_CSV_ROWS = 5000
ALIASES = {
    "url": {"url", "website", "site", "domain", "link", "site_url", "website_url"},
    "name": {"name", "title", "site_name", "display_name"},
    "category": {"category", "type", "backlink_type", "kind"},
    "submission_url": {"submission_url", "submit_url", "submission", "submission_page", "submit"},
    "notes": {"notes", "note", "comment", "comments", "description"},
}
POSITIONAL = ["url", "name", "category", "submission_url", "notes"]


_SITE_LIKE = re.compile(r"(://|^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(/|$))", re.I)


class CsvError(ValueError):
    pass


def normalize_category(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    return raw.strip().lower().replace("-", "_").replace(" ", "_")[:60]


@dataclass
class ParsedCsv:
    candidates: list
    row_errors: list      # [{"row": n, "error": "..."}]
    unknown_categories: list


def parse_seed_csv(text: str) -> ParsedCsv:
    """Turn uploaded CSV text into Candidates. Accepts , ; or tab separated files, with or without a header."""
    if len(text.encode("utf-8", errors="ignore")) > MAX_CSV_BYTES:
        raise CsvError("The file is larger than 2 MB. Split it into smaller files.")
    text = text.lstrip("﻿").strip()
    if not text:
        raise CsvError("The file is empty.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    numbered = [(reader.line_num, r) for r in reader if any(c.strip() for c in r)]   # (line in the file, cells)
    if not numbered:
        raise CsvError("The file has no rows.")
    rows = [r for _n, r in numbered]
    first = [c.strip().lower().replace(" ", "_") for c in rows[0]]
    mapping: dict[str, int] = {}
    first_is_data = any(_SITE_LIKE.search(c.strip()) for c in rows[0])   # a header never contains a domain
    for field, names in ({} if first_is_data else ALIASES).items():
        for i, c in enumerate(first):
            if c in names and field not in mapping:
                mapping[field] = i
    has_header = "url" in mapping
    if not has_header and mapping:
        raise CsvError("The first row looks like a header but has no 'url' (or 'website' / 'domain') column.")
    if has_header:
        numbered = numbered[1:]
    else:                         # no header row: columns are url, name, category, submission_url, notes
        mapping = {f: i for i, f in enumerate(POSITIONAL)}
    if len(numbered) > MAX_CSV_ROWS:
        raise CsvError(f"Too many rows ({len(numbered)}). The limit is {MAX_CSV_ROWS} per file.")

    def cell(row, field):
        i = mapping.get(field)
        return row[i].strip() if i is not None and i < len(row) and row[i].strip() else None

    candidates, errors, unknown = [], [], set()
    for n, row in numbered:   # n = the line number in the file, as a spreadsheet shows it
        url = cell(row, "url")
        if not url:
            errors.append({"row": n, "error": "no URL in this row"})
            continue
        cat = normalize_category(cell(row, "category"))
        if cat and cat not in BACKLINK_TYPES:
            unknown.add(cat)
        candidates.append(Candidate(url=url if "://" in url else "https://" + url, name=(cell(row, "name") or None),
                                    category=cat, submission_url=cell(row, "submission_url"),
                                    notes=cell(row, "notes"), source="csv_seed"))
    if not candidates:
        raise CsvError("No usable rows found. The first column (or a column named 'url') must hold the website.")
    return ParsedCsv(candidates, errors, sorted(unknown))


# ----------------------------------------------------------------- library
def library_query(db: Session, *, q=None, category=None, status=None, client_id=None, unused_by_client=None,
                  limit=100, offset=0):
    """Rows of the Known Sites Library with usage counts (never client names)."""
    used = (select(ClientSiteUsage.site_id, func.count(func.distinct(ClientSiteUsage.client_id)).label("clients"))
            .group_by(ClientSiteUsage.site_id).subquery())
    live = (select(BacklinkSubmission.site_id, func.count().label("live"))
            .where(BacklinkSubmission.status == "live").group_by(BacklinkSubmission.site_id).subquery())
    stmt = (select(BacklinkSite, func.coalesce(used.c.clients, 0), func.coalesce(live.c.live, 0))
            .outerjoin(used, used.c.site_id == BacklinkSite.id).outerjoin(live, live.c.site_id == BacklinkSite.id))
    if q:
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(BacklinkSite.normalized_domain.like(like) | func.lower(func.coalesce(BacklinkSite.display_name, "")).like(like))
    if category:
        stmt = stmt.where(BacklinkSite.category == category)
    if status:
        stmt = stmt.where(BacklinkSite.status == status)
    if unused_by_client:
        stmt = stmt.where(~BacklinkSite.id.in_(select(ClientSiteUsage.site_id).where(ClientSiteUsage.client_id == unused_by_client)))
        stmt = stmt.where(BacklinkSite.status.not_in(NON_REUSABLE_STATUSES))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.execute(stmt.order_by(BacklinkSite.created_at.desc(), BacklinkSite.normalized_domain)
                      .limit(limit).offset(offset)).all()
    mine = set()
    if client_id:
        mine = set(db.scalars(select(ClientSiteUsage.site_id).where(ClientSiteUsage.client_id == client_id)))
    return total, [(s, clients, nlive, s.id in mine) for s, clients, nlive in rows]


# --------------------------------------------------------------- diversity
ACTIVE = ("pending", "in_progress", "submitted", "live", "lost")
MIN_FOR_WARNINGS = 10        # below this many backlinks, percentages mean little, so no warnings are raised
MAX_TYPE_SHARE = 0.40
MIN_TYPES = 5
MAX_NOFOLLOW_SHARE = 0.60


def client_distribution(db: Session, client_id) -> dict:
    """Counted from the client's real submissions (failed/rejected excluded)."""
    rows = db.execute(
        select(BacklinkSubmission.backlink_type, BacklinkSite.category, BacklinkSite.normalized_domain,
               BacklinkSubmission.status, BacklinkSubmission.is_dofollow)
        .outerjoin(BacklinkSite, BacklinkSite.id == BacklinkSubmission.site_id)
        .where(BacklinkSubmission.client_id == client_id, BacklinkSubmission.status.in_(ACTIVE))).all()
    total = len(rows)
    by_type = Counter((t or c or "unspecified") for t, c, _d, _s, _f in rows)
    verified = [r for r in rows if r[4] is not None]
    dofollow = sum(1 for r in verified if r[4])
    status = Counter(r[3] for r in rows)
    domains = {r[2] for r in rows if r[2]}
    tlds = Counter(d.rsplit(".", 1)[-1] for d in domains)

    warnings = []
    if total >= MIN_FOR_WARNINGS:
        top, n = by_type.most_common(1)[0]
        if n / total > MAX_TYPE_SHARE:
            warnings.append({"code": "type_concentration",
                             "message": f"{round(100 * n / total)}% of backlinks are '{top.replace('_', ' ')}'. "
                                        f"Aim for no more than {round(MAX_TYPE_SHARE * 100)}% in one type."})
        named = [t for t in by_type if t not in ("unspecified", "other")]
        if len(named) < MIN_TYPES:
            warnings.append({"code": "few_types",
                             "message": f"Only {len(named)} backlink types are used. Aim for at least {MIN_TYPES}."})
        if len(verified) >= MIN_FOR_WARNINGS and (len(verified) - dofollow) / len(verified) > MAX_NOFOLLOW_SHARE:
            warnings.append({"code": "mostly_nofollow",
                             "message": f"{round(100 * (len(verified) - dofollow) / len(verified))}% of verified backlinks are nofollow."})
        if by_type.get("unspecified", 0) / total > 0.3:
            warnings.append({"code": "untyped", "message": "Many backlinks have no type, so diversity can't be measured well. Set a type when logging."})
    else:
        warnings.append({"code": "too_few", "message": f"Only {total} backlinks so far. Diversity warnings start at {MIN_FOR_WARNINGS}."})
    return {
        "total": total, "unique_domains": len(domains), "live": status.get("live", 0),
        "by_type": [{"type": t, "count": n, "share": round(n / total, 3)} for t, n in by_type.most_common()] if total else [],
        "unused_types": [t for t in BACKLINK_TYPES if t not in by_type and t != "other"],
        "by_status": dict(status), "by_tld": [{"tld": t, "count": n} for t, n in tlds.most_common(8)],
        "verified": len(verified), "dofollow": dofollow, "nofollow": len(verified) - dofollow,
        "warnings": warnings,
    }


def suggestions_for_client(db: Session, client_id, limit=20) -> dict:
    """Sites the client has not used, ranked so the least-used backlink types come first."""
    dist = client_distribution(db, client_id)
    share = {x["type"]: x["share"] for x in dist["by_type"]}
    taken = set(db.scalars(select(ClientSiteUsage.site_id).where(ClientSiteUsage.client_id == client_id)))
    usage = dict(db.execute(select(ClientSiteUsage.site_id, func.count()).group_by(ClientSiteUsage.site_id)).all())
    sites = db.scalars(select(BacklinkSite).where(BacklinkSite.status.not_in(NON_REUSABLE_STATUSES))).all()
    scored = []
    for s in sites:
        if s.id in taken:
            continue
        cat = s.category
        if cat in share:
            score, why = 1 - share[cat], f"Client has {round(share[cat] * 100)}% of its backlinks in '{cat.replace('_', ' ')}'"
        elif cat:
            score, why = 1.0, f"Client has no '{cat.replace('_', ' ')}' backlinks yet"
        else:
            score, why = 0.5, "Site has no category; add one to rank it properly"
        scored.append((score, usage.get(s.id, 0), s.normalized_domain, s, why))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    return {"total_candidates": len(scored), "items": [
        {"id": s.id, "domain": s.normalized_domain, "name": s.display_name, "category": s.category,
         "status": s.status, "times_used": u, "reason": why} for _sc, u, _d, s, why in scored[:limit]],
        "distribution_total": dist["total"]}
