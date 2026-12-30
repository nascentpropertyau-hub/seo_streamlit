import pandas as pd
import streamlit as st

from st_app import api, ui
from st_app.views.backlinks import history_lines

SITE_STATUSES = ["new_opportunity", "not_reviewed", "approved", "rejected", "assigned", "submitted", "live", "unavailable", "duplicate"]


def _use(site_id: str, client_id: str, domain: str) -> None:
    try:
        api.post(f"/sites/{site_id}/reuse", {"client_id": client_id})
    except api.ApiError as exc:
        if exc.status == 409 and isinstance(exc.detail, dict):
            st.session_state["disc_dup"] = {**exc.detail, "site_id": site_id, "client_id": client_id}
            st.rerun()
        ui.fail(exc)
        return
    ui.flash(f"{domain} is now assigned to this client. Log the backlink under My backlinks.")
    st.rerun()


def _duplicate_box(client_id: str) -> None:
    dup = st.session_state.get("disc_dup")
    if not dup or dup["client_id"] != client_id:
        return
    with st.container(border=True):
        st.warning(f"**Duplicate blocked:** {ui.md(dup['message'])} ({ui.md(dup['domain'])})")
        history_lines(dup["history"])
        if not dup["can_override"]:
            st.caption("Only an administrator can override this. Ask one and give the reason.")
            return
        reason = st.text_input("OVERRIDE DUPLICATE RESTRICTION: reason (at least 15 characters)", key="dup_reason")
        if st.button("Override and allow one more use", type="primary"):
            try:
                api.post("/overrides", {"site_id": dup["site_id"], "scope": "client", "client_id": client_id, "reason": reason})
                api.post(f"/sites/{dup['site_id']}/reuse", {"client_id": client_id})
            except api.ApiError as exc:
                ui.fail(exc)
                return
            st.session_state.pop("disc_dup", None)
            st.session_state.pop("dup_reason", None)
            ui.flash("Override recorded and the site assigned.")
            st.rerun()


def _import(client_id) -> None:
    st.caption("Upload your own seed list. Columns: url (required), name, category, submission_url, notes. "
               "Every site goes through the duplicate check; only new sites are saved.")
    upload = st.file_uploader("CSV file", type=["csv", "txt"])
    pasted = st.text_area("Or paste CSV text", placeholder="url,name,category\nexample-directory.com,Example Directory,business_directory")
    if not client_id:
        st.caption("No client selected: sites are added to the library only.")
    if st.button("Check and import", type="primary", disabled=not (upload or pasted.strip())):
        if upload and upload.size > 2_000_000:
            st.error("That file is larger than 2 MB. Split it into smaller files.")
            return
        text = upload.getvalue().decode("utf-8-sig", errors="replace") if upload else pasted
        try:
            with st.spinner("Checking..."):
                st.session_state["disc_result"] = api.post("/discovery/import", {"csv_text": text, "client_id": client_id})
        except api.ApiError as exc:
            st.session_state.pop("disc_result", None)
            ui.fail(exc)
    res = st.session_state.get("disc_result")
    if not res:
        return
    ui.metrics([("Rows read", res["total"]), ("New sites saved", res["new"]), ("Duplicates excluded", res["duplicate"]),
                ("Invalid", res["invalid"] + len(res["skipped_rows"]))])
    if res["unknown_categories"]:
        st.warning("Unknown categories (saved as typed, not counted towards diversity): " + ui.md(", ".join(res["unknown_categories"])))
    if res["skipped_rows"]:
        st.info(ui.md("Skipped: " + "; ".join(f"line {r['row']} ({r['error']})" for r in res["skipped_rows"])))
    ui.table([{"Input": r["input"], "Domain": r["domain"], "Result": r["result"],
               "Detail": r["error"] or (ui.label(r["duplicate"]["reason"]) if r["duplicate"] else "saved")} for r in res["rows"]])
    for r in [r for r in res["rows"] if r["duplicate"]][:50]:
        with st.expander(ui.md(f"History: {r['domain']}")):
            history_lines(r["duplicate"]["history"])


def _library(client_id, types) -> None:
    cols = st.columns(4)
    q = cols[0].text_input("Search domain or name", key="lib_q", max_chars=100)
    category = cols[1].selectbox("Category", [""] + types, format_func=lambda t: ui.label(t) or "All categories")
    status = cols[2].selectbox("Status", [""] + SITE_STATUSES, format_func=lambda t: ui.label(t) or "All statuses")
    unused = cols[3].checkbox("Not yet used by this client", disabled=not client_id)
    data = ui.load(api.get, "/sites", q=q, category=category, status=status, client_id=client_id,
                   unused_by_client=bool(client_id and unused), limit=200)
    if not data["items"]:
        st.info("No sites to show. Import a CSV seed list on the first tab.")
        return
    ui.table([{"Site": s["domain"], "Name": s["name"], "Category": ui.label(s["category"]), "Status": ui.label(s["status"]),
               "Clients using": s["clients_using"], "Live links": s["live_backlinks"],
               "Used by this client": "yes" if s["used_by_this_client"] else ""} for s in data["items"]])
    st.caption(f"{data['total']} site(s), showing {len(data['items'])}")
    sites = {s["id"]: s for s in data["items"]}
    chosen = ui.pick("Site actions", {i: s["domain"] for i, s in sites.items()}, "lib_pick", none="Select a site")
    if not chosen:
        return
    s = sites[chosen]
    if s["used_by_this_client"]:
        st.caption("This client has already used this site.")
    if st.button("Use for client", disabled=not client_id, help="Choose a client in the menu"):
        _use(s["id"], client_id, s["domain"])
    if ui.is_staff():
        new = st.selectbox("Set status", SITE_STATUSES, index=SITE_STATUSES.index(s["status"]) if s["status"] in SITE_STATUSES else 0,
                           format_func=ui.label, key=f"lib_status_{chosen}")
        if st.button("Save status"):
            ui.attempt(lambda: api.patch(f"/sites/{chosen}", {"status": new}), "Status saved.")


def _suggestions(client_id) -> None:
    if not client_id:
        st.info("Choose a client in the menu to see suggestions.")
        return
    data = ui.load(api.get, f"/clients/{client_id}/suggestions")
    st.caption("Sites this client has not used, ranked so the backlink types it has least of come first.")
    if not data["items"]:
        st.info("No unused sites left in the library for this client. Import more seed lists.")
    for s in data["items"]:
        cols = st.columns([4, 1])
        cols[0].markdown(f"**{ui.md(s['domain'])}** {ui.md(ui.label(s['category']) or 'no category')}  \n"
                         f"{ui.md(s['reason'])} · used by {s['times_used']} client(s)")
        if cols[1].button("Use for client", key=f"sug_{s['id']}"):
            _use(s["id"], client_id, s["domain"])


def _diversity(client_id) -> None:
    if not client_id:
        st.info("Choose a client in the menu to see its backlink diversity.")
        return
    d = ui.load(api.get, f"/clients/{client_id}/diversity")
    ui.metrics([("Backlinks (active)", d["total"], "Failed and rejected excluded"), ("Unique domains", d["unique_domains"]),
                ("Verified live", d["live"]),
                ("Dofollow (verified)", f"{round(100 * d['dofollow'] / d['verified'])}%" if d["verified"] else None)])
    for w in d["warnings"]:
        (st.info if w["code"] == "too_few" else st.warning)(ui.md(w["message"]))
    if d["by_type"]:
        st.bar_chart(pd.DataFrame({"type": [ui.label(x["type"]) for x in d["by_type"]], "backlinks": [x["count"] for x in d["by_type"]]}),
                     x="type", y="backlinks", horizontal=True)
    else:
        st.caption("No backlinks logged for this client yet.")
    if d["unused_types"]:
        st.markdown("**Types not used yet:** " + ui.md(", ".join(ui.label(t) for t in d["unused_types"])))


def _overrides(clients: dict) -> None:
    st.caption("Each override is single-use, recorded with your name, date and reason, and can never be edited or deleted.")
    with st.form("override"):
        domain = st.text_input("Site domain", placeholder="example-directory.com")
        scope = st.selectbox("Scope", ["client", "global", "both"],
                             format_func={"client": "One more use for a client", "global": "One more company-wide suggestion", "both": "Both"}.get)
        client_id = ui.client(clients)
        st.caption(f"Client: **{ui.md(clients[client_id])}**" if client_id else
                   "For one client, choose it in the menu. Company-wide needs none.")
        reason = st.text_input("Reason (at least 15 characters)")
        if st.form_submit_button("Record override"):
            wanted = domain.strip().lower().removeprefix("www.")
            try:
                found = api.get("/sites", q=wanted, limit=200)["items"]
                site = next((s for s in found if s["domain"] == wanted), None)
                if not site:
                    st.error("No site with that exact domain is in the library.")
                else:
                    api.post("/overrides", {"site_id": site["id"], "scope": scope, "client_id": client_id, "reason": reason})
                    ui.flash(f"Override recorded for {site['domain']}. It allows exactly one more use.")
                    st.rerun()
            except api.ApiError as exc:
                ui.fail(exc)
    ui.table([{"Date": ui.when(o["created_at"]), "Site": o["domain"], "Scope": o["scope"], "Client": o["client_name"] or "—",
               "Admin": o["admin_name"], "Reason": o["reason"]} for o in ui.load(api.get, "/overrides")], "No overrides yet.")


def render() -> None:
    clients = ui.options(ui.load(api.get, "/clients"))
    client_id = ui.client(clients)
    types = ui.load(api.get, "/backlinks/meta")["types"]
    _duplicate_box(client_id)
    names = ["Import CSV", "Known Sites Library", "Suggestions", "Diversity"]
    if ui.user()["role"] == "admin":
        names.append("Overrides")
    tabs = ui.tabs(names, "disc_tabs")
    with tabs[0]:
        _import(client_id)
    with tabs[1]:
        _library(client_id, types)
    with tabs[2]:
        _suggestions(client_id)
    with tabs[3]:
        _diversity(client_id)
    if len(tabs) > 4:
        with tabs[4]:
            _overrides(clients)
