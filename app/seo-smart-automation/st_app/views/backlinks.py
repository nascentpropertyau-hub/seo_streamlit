import streamlit as st

from st_app import api, ui

OUTCOME = {"ok": "Link found", "link_removed": "Page loads, link is gone", "page_gone": "Page deleted (404/410)",
           "server_error": "Server error", "inaccessible": "Page unreachable or blocking checks",
           "inconclusive": "Inconclusive (page too large)", "no_referring_url": "No page URL to check"}


def history_lines(history: list[dict]) -> None:
    for h in history:
        text = f"{ui.when(h['at'])} — {h['event']}"
        if h.get("kind"):
            text += f" ({ui.label(h['kind'])})"
        if h.get("status"):
            text += f", {ui.label(h['status'])}"
        if h.get("client"):
            text += f" for {h['client']}"
        if h.get("by"):
            text += f" by {h['by']}"
        if h.get("via_override"):
            text += " [admin override]"
        st.markdown(f"- {ui.md(text)}")


def _log_form(clients: dict, types: list[str]) -> None:
    dup = st.session_state.get("bl_dup")
    with st.expander("Log a backlink", expanded=bool(dup)):
        with st.form("bl_form"):
            cols = st.columns(2)
            with cols[0]:
                client_id = ui.pick("Client", clients, "bl_f_client", none="Select a client")
                site_url = st.text_input("Directory / site where it is placed", key="bl_f_site",
                                         placeholder="https://example-directory.com")
                target_url = st.text_input("Client page being linked to", key="bl_f_target",
                                           placeholder="https://client.com/services")
            with cols[1]:
                kind = st.selectbox("Backlink type", [""] + types, key="bl_f_type", format_func=lambda t: ui.label(t) or "—")
                submission_url = st.text_input("Submission page (optional)", key="bl_f_sub")
                anchor = st.text_input("Anchor text", key="bl_f_anchor")
            notes = st.text_input("Notes", key="bl_f_notes")
            reason = None
            if dup:
                st.warning(f"**Duplicate blocked:** {ui.md(dup['message'])} ({ui.md(dup['domain'])})")
                history_lines(dup["history"])
                if dup["can_override"]:
                    reason = st.text_input("OVERRIDE DUPLICATE RESTRICTION: reason (at least 15 characters, saved with your name and date)")
                    st.caption("Save again to apply the override. It is single-use.")
                else:
                    st.caption("Only an administrator can override this restriction. Ask one, giving the reason.")
            if st.form_submit_button("Save", type="primary"):
                body = {"client_id": client_id, "site_url": site_url, "target_url": target_url, "submission_url": submission_url,
                        "anchor_text": anchor, "backlink_type": kind, "notes": notes, "override_reason": reason}
                if not client_id:
                    st.error("Choose a client.")
                    return
                try:
                    api.post("/backlinks", {k: v for k, v in body.items() if v})
                except api.ApiError as exc:
                    if exc.status == 409 and isinstance(exc.detail, dict):
                        st.session_state["bl_dup"] = exc.detail
                        st.rerun()
                    ui.fail(exc)
                    return
                for key in ("bl_dup", "bl_f_site", "bl_f_target", "bl_f_sub", "bl_f_anchor", "bl_f_notes", "bl_f_type"):
                    st.session_state.pop(key, None)
                ui.flash("Backlink saved. It is shown as live only once a check finds the link.")
                st.rerun()


def render() -> None:
    st.title("Backlink Management")
    meta = ui.load(api.get, "/backlinks/meta")
    clients = ui.options(ui.load(api.get, "/clients"))
    if ui.is_staff() and st.button("Verify all now"):
        try:
            with st.spinner("Checking backlinks..."):
                r = api.post("/backlinks/verify-due")
        except api.ApiError as exc:
            ui.fail(exc)
        else:
            st.success(f"Checked {r['checked']}: {r['became_live']} became live, {r['became_lost']} lost, {r['errors']} errors.")
    _log_form(clients, meta["types"])

    cols = st.columns(3)
    with cols[0]:
        client_id = ui.pick("Client", clients, "bl_client", none="All clients")
    status = cols[1].selectbox("Status", [""] + meta["statuses"], key="bl_status", format_func=lambda s: ui.label(s) or "All statuses")
    query = cols[2].text_input("Search domain or URL", key="bl_q", max_chars=200)
    data = ui.load(api.get, "/backlinks", client_id=client_id, status=status, q=query)
    ui.metrics([(ui.label(s), data["counts"][s]) for s in meta["statuses"]], per_row=len(meta["statuses"]))
    rows = data["items"]
    if not rows:
        st.info("No backlinks to show. Log one after you submit it.")
        return
    ui.table([{"Site": (r["site_domain"] or "") + (" (DEMO)" if r["is_demo"] else ""), "Client": r["client_name"],
               "Target": r["target_url"], "Status": ui.label(r["status"]),
               "Link": "—" if r["is_dofollow"] is None else "dofollow" if r["is_dofollow"] else "nofollow",
               "Failed checks": r["failed_checks"], "Last check": ui.when(r["last_checked_at"]) if r["last_checked_at"] else "not checked",
               "Result": OUTCOME.get(r["last_outcome"], r["last_outcome"] or ""), "Owner": r["assigned_name"]} for r in rows])
    names = {r["id"]: f"{r['site_domain']} · {r['client_name']} · {ui.label(r['status'])} · {r['target_url']}" for r in rows}
    chosen = ui.pick("Open a backlink", names, "bl_pick", none="Select a backlink")
    if chosen:
        _detail(ui.load(api.get, f"/backlinks/{chosen}"), meta)


def _detail(d: dict, meta: dict) -> None:
    sid = d["id"]
    with st.container(border=True):
        st.subheader(f"{ui.md(d['site_domain'])} · {ui.label(d['status'])}")
        dofollow = "not verified" if d["is_dofollow"] is None else "dofollow" if d["is_dofollow"] else "nofollow / ugc / sponsored"
        for name, value in [("Client", d["client_name"]), ("Target page", d["target_url"]), ("Expected anchor", d["anchor_text"]),
                            ("Anchor found", d["found_anchor"]), ("Link type", dofollow), ("Referring page status", d["last_http_status"]),
                            ("Target page status", d["target_http_status"]), ("Last verified live", ui.when(d["verified_at"])),
                            ("Last checked", ui.when(d["last_checked_at"]))]:
            st.markdown(f"**{name}:** {ui.md(value if value is not None else '—')}")
        ref = st.text_input("Page where the backlink appears (the system checks this page)", value=d["referring_url"] or "", key=f"ref_{sid}")
        cols = st.columns(5)
        if cols[0].button("Save page URL", key=f"save_{sid}"):
            ui.attempt(lambda: api.patch(f"/backlinks/{sid}", {"referring_url": ref}), "Page URL saved.")
        for i, status in enumerate(meta["manual_transitions"].get(d["status"], []), start=1):
            if cols[i % 5].button(f"Mark {ui.label(status)}", key=f"st_{status}_{sid}"):
                ui.attempt(lambda: api.post(f"/backlinks/{sid}/status", {"status": status, "referring_url": ref or None}), "Status updated.")
        if d["status"] in ("submitted", "live", "lost"):
            if st.button("Verify now", type="primary", key=f"ver_{sid}", disabled=not d["referring_url"], help="Save the page URL first"):
                ui.attempt(lambda: api.post(f"/backlinks/{sid}/verify"), "Check completed.")
        if d["status"] == "submitted":
            st.caption("Submitted is not live. It becomes live only when a check finds the link on the page.")
        st.markdown("**Verification history**")
        if not d["checks"]:
            st.caption("Not verified yet.")
        for c in d["checks"]:
            change = c["status_after"] if c["status_before"] == c["status_after"] else f"{c['status_before']} → {c['status_after']}"
            text = f"{ui.when(c['checked_at'])}: {OUTCOME.get(c['outcome'], c['outcome'])} · HTTP {c['http_status'] or '—'} · target {c['target_http_status'] or '—'} · {change}"
            if c["link_found"]:
                text += f" · {'dofollow' if c['is_dofollow'] else 'nofollow'} · “{c['anchor_found']}”"
            detail = c["detail"] or {}
            extra = detail.get("error") or ", ".join(ui.label(e) for e in detail.get("events") or [])
            st.markdown(f"- {ui.md(text + (' · ' + extra if extra else ''))}")
