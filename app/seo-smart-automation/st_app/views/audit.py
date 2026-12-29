import re
from urllib.parse import urlsplit

import pandas as pd
import streamlit as st

from app.services.audit.simple_report import ReportError, build_report, to_docx
from st_app import api, ui
from st_app.views import site_audit

METRICS = {"lcp_ms": "Largest Contentful Paint (LCP)", "inp_ms": "Interaction to Next Paint (INP)",
           "cls": "Cumulative Layout Shift (CLS)", "fcp_ms": "First Contentful Paint (FCP)", "ttfb_ms": "Time to First Byte (TTFB)"}


def _manage(client_id) -> None:
    cols = st.columns(2)
    if client_id:
        with cols[0].expander("Add a website to this client"), st.form("add_site", clear_on_submit=True):
            url = st.text_input("URL", placeholder="example.com")
            niche = st.text_input("Niche")
            country = st.text_input("Country")
            if st.form_submit_button("Save website"):
                ui.attempt(lambda: api.post("/websites", {"client_id": client_id, "url": url, "niche": niche or None,
                                                          "country": country or None}), "Website saved.")
    if ui.is_staff():
        with cols[1].expander("New client"), st.form("add_client", clear_on_submit=True):
            name = st.text_input("Client name")
            if st.form_submit_button("Save client"):
                ui.attempt(lambda: api.post("/clients", {"name": name}), "Client saved.")


def _table(rows, columns=None) -> None:
    frame = pd.DataFrame([[ui.md(v) for v in r] for r in rows], columns=columns or ["Item", "Result"])
    st.table(frame.set_index(frame.columns[0]))


def _quick_report() -> None:
    st.subheader("SEO Audit Report")
    with st.form("quick_report"):
        url = st.text_input("Website link", placeholder="https://example.com")
        submitted = st.form_submit_button("Generate report", type="primary")
    if submitted:
        st.session_state.pop("quick_result", None)
        try:
            with st.spinner("Checking the page..."):
                report = build_report(url)
                st.session_state["quick_result"] = (report, to_docx(report))
        except ReportError as exc:
            st.error(ui.md(exc))
    if "quick_result" not in st.session_state:
        return
    report, data = st.session_state["quick_result"]
    host = re.sub(r"[^A-Za-z0-9]+", "_", urlsplit(report["url"]).hostname or "site")
    st.download_button("Download Word report", data, f"seo_report_{host}.docx",
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    st.caption(f"URL Analyzed: {ui.md(report['url'])}")
    st.markdown("**1. Meta Title Audit**")
    _table(report["title"])
    st.markdown("**2. Meta Description Audit**")
    _table(report["description"])
    st.markdown("**3. Missing Image Alt Text**")
    if report["missing_alt"]:
        st.markdown("\n".join(f"- {ui.md(src)}" for src in report["missing_alt"]))
    else:
        st.markdown("✅ All images have alt text.")
    st.markdown("**4. Advanced SEO Checks**")
    _table(report["checks"], ["Check", "Status", "Recommendation"])


def render() -> None:
    st.title("Website Audit")
    _quick_report()
    st.divider()
    site_audit.render()
    st.divider()
    clients = ui.options(ui.load(api.get, "/clients"))
    st.subheader("Run a new audit")
    cols = st.columns(2)
    with cols[0]:
        client_id = ui.pick("Client", clients, "audit_client", none="Select a client")
    sites = ui.load(api.get, "/websites", client_id=client_id) if client_id else []
    with cols[1]:
        site_id = ui.pick("Website", ui.options(sites, "domain"), "audit_site", none="Enter a URL instead")
    with st.form("run_audit"):
        url = st.text_input("URL", placeholder="https://example.com", disabled=bool(site_id),
                            help="Leave the website above on 'Enter a URL instead' to type one.")
        cols = st.columns(2)
        pages = cols[0].number_input("Pages to crawl", 1, 50, 25)
        speed = cols[1].checkbox("Include PageSpeed analysis", value=True)
        if st.form_submit_button("Run audit", type="primary", disabled=not client_id):
            body = {"client_id": client_id, "max_pages": int(pages), "run_pagespeed": speed}
            body.update({"website_id": site_id} if site_id else {"url": url})
            try:
                with st.spinner("Auditing. This can take a few minutes; keep this page open."):
                    result = api.post("/audits", body)
            except api.ApiError as exc:
                ui.fail(exc)
            else:
                st.session_state["audit_pick"] = result["id"]
                st.rerun()
    _manage(client_id)

    st.subheader("Audit history")
    audits = ui.load(api.get, "/audits")
    if not audits:
        st.caption("No audits yet.")
        return
    ui.table([{"Website": a["url"], "Client": clients.get(a["client_id"], ""), "Status": a["status"],
               "Errors": (a["summary"] or {}).get("errors"), "Warnings": (a["summary"] or {}).get("warnings"),
               "Tips": (a["summary"] or {}).get("recommendations"), "Date": ui.when(a["created_at"])} for a in audits])
    names = {a["id"]: f"{a['url']} · {ui.when(a['created_at'])} · {a['status']}" for a in audits}
    chosen = ui.pick("Open an audit", names, "audit_pick", none="Select an audit")
    if chosen:
        _detail(ui.load(api.get, f"/audits/{chosen}"))


def _detail(d: dict) -> None:
    st.divider()
    st.subheader(f"Results for {ui.md(d['url'])}")
    if d["status"] in ("queued", "running"):
        st.info("Audit in progress.")
        if st.button("Refresh"):
            st.rerun()
    if d["status"] == "failed":
        st.error("The audit failed: " + ui.md(d["error"]))
    summary = d["summary"] or {}
    if h := summary.get("health"):
        ssl = h.get("ssl")
        st.markdown("**Website health**")
        ui.metrics([
            ("Availability", "Online" if h.get("available") else "Not reachable"),
            ("HTTP status", str(h.get("status_code") or h.get("error") or "-")),
            ("Response time", f"{h['response_ms']} ms" if h.get("response_ms") is not None else "-"),
            ("SSL certificate", ("Valid" if ssl.get("valid") else "Problem") if ssl else "No HTTPS",
             f"{ssl.get('days_left')} days left" if ssl and ssl.get("valid") else None),
        ])
        st.caption(f"Final URL: {ui.md(h.get('final_url') or '-')} · Server: {ui.md(h.get('server') or '-')}")
        for r in h.get("redirect_chain") or []:
            st.caption(ui.md(f"{r['status']}: {r['from']} → {r['to']}"))
    for p in d["performance"]:
        st.markdown(f"**{p['strategy'].title()} performance** {ui.label(p['rating'])}")
        if p["error"]:
            st.caption(ui.md(p["error"]))
        if p["score"] is not None:
            st.metric("Score", f"{p['score']}/100")
        if p["metrics"]:
            ui.table([{"Metric": METRICS.get(k, k), "Value": f"{m['value']}{'' if k == 'cls' else ' ms'}",
                       "Source": m["source"], "Rating": ui.label(m["rating"])} for k, m in p["metrics"].items()])
        for r in p["recommendations"] or []:
            saving = f" (up to {r['savings_ms']} ms)" if r["savings_ms"] > 0 else ""
            st.markdown(f"- {ui.md(r['title'])}{saving}")
    if d["status"] == "completed":
        groups = [("error", "Errors"), ("warning", "Warnings"), ("recommendation", "Recommendations")]
        by = {k: [i for i in d["issues"] if i["severity"] == k] for k, _ in groups}
        for tab, (key, title) in zip(st.tabs([f"{t} ({len(by[k])})" for k, t in groups]), groups):
            with tab:
                ui.table([{"Area": i["category"], "Issue": i["message"], "Page": i["page_url"] or ""} for i in by[key]],
                         "Nothing to report here.")
    if d["pages"]:
        st.markdown(f"**Crawled pages ({summary.get('pages_crawled')})**")
        st.caption(f"{summary.get('links_checked', 0)} extra internal links verified; "
                   f"{summary.get('skipped_by_robots', 0)} skipped because robots.txt disallows them.")
        ui.table([{"URL": p["url"], "Status": p["status_code"], "Title": p["title"], "H1": p["h1_count"],
                   "No alt": p["images_missing_alt"], "Internal": p["internal_links"], "External": p["external_links"]}
                  for p in d["pages"]])
