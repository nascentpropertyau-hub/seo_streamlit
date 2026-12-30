import pandas as pd
import streamlit as st

from st_app import api, ui
from st_app.views import index_check

AREAS = {"site": "Website reachable", "robots": "robots.txt", "sitemap": "Sitemap", "redirects": "Redirects", "canonical": "Canonical & indexing"}
AREA_TEXT = {"ok": "No issues", "notice": "Recommendations", "warning": "Warnings", "error": "Errors", "skipped": "Not checked"}


@st.fragment(run_every=2)
def _wait(website_id: str) -> None:
    if not ui.load(api.get, f"/websites/{website_id}/technical")["active_scan"]:
        st.rerun()
    st.info("Scan in progress. This usually takes under a minute; the page updates by itself.")


def render() -> None:
    st.caption("Checks robots.txt, the sitemap, redirects and canonical tags. Scans only read public pages; nothing is changed on the site.")
    index_check.render()
    st.divider()
    clients = ui.options(ui.load(api.get, "/clients"))
    chosen = ui.client(clients)
    overview = [o for o in ui.load(api.get, "/technical/overview") if chosen in (None, o["client_id"])]
    if not overview:
        st.info("No websites yet. Add a client website on the Website audit tab first.")
        return
    ui.table([{"Website": o["domain"] + (" (DEMO)" if o["is_demo"] else ""), "Client": clients.get(o["client_id"], ""),
               "Errors": o["errors"], "Warnings": o["warnings"], "Tips": o["recommendations"], "New errors": o["new_errors"],
               "Last scan": "Scanning…" if o["scanning"] else ui.when(o["last_scan_at"]) if o["last_scan_at"] else "Never scanned"}
              for o in overview])
    names = {o["website_id"]: f"{o['domain']} · {clients.get(o['client_id'], '')}" for o in overview}
    wid = ui.pick("Open a website", names, "tech_site", none="Select a website")
    if not wid:
        return
    view = ui.load(api.get, f"/websites/{wid}/technical")
    st.subheader(ui.md(view["website"]["domain"]))
    scanning = bool(view["active_scan"])
    if st.button("Scan now", type="primary", disabled=scanning):
        ui.attempt(lambda: api.post(f"/websites/{wid}/technical/scans"))
    if scanning:
        _wait(wid)
    elif view["last_failed"]:
        st.error("The last scan failed: " + ui.md(view["last_failed"]["error"]))
    if not view["latest"]:
        if not scanning:
            st.info("This website has not been scanned yet.")
        return
    sm, facts = view["latest"]["summary"], view["latest"]["summary"]["facts"]
    extra = f" · {facts['sitemap_urls']:,} sitemap URLs ({facts.get('sitemap_urls_checked', 0)} status-checked, {facts.get('pages_inspected', 0)} pages read)" if "sitemap_urls" in facts else ""
    st.caption(f"Last scan {ui.when(view['latest']['finished_at'])} · {facts.get('requests', 0)} requests{extra}")
    ui.metrics([(AREAS[a], AREA_TEXT[sm["areas"][a]]) for a in AREAS if a in sm["areas"] and not (a == "site" and sm["areas"][a] == "skipped")], per_row=5)
    first = sm["first_scan"]
    ui.metrics([("Errors", sm["errors"]), ("Warnings", sm["warnings"]), ("Recommendations", sm["recommendations"]),
                ("New since last scan", None if first else sm["new"], "First scan: nothing to compare" if first else f"{sm['new_errors']} of them errors"),
                ("Fixed since last scan", None if first else sm["fixed"])], per_row=5)
    if sm.get("not_rechecked"):
        st.warning(f"{sm['not_rechecked']} problem(s) from the previous scan could not be checked again. They are not counted as fixed.")
    cols = st.columns(2)
    severity = cols[0].selectbox("Severity", ["all", "error", "warning", "recommendation"], key="tech_sev")
    area = cols[1].selectbox("Area", ["all", *AREAS], format_func=lambda a: AREAS.get(a, "all"), key="tech_area")
    shown = [f for f in view["findings"] if severity in ("all", f["severity"]) and area in ("all", f["area"])]

    def row(f):
        detail = f["detail"] or {}
        note = ", ".join(map(str, detail.get("examples") or [])) or "; ".join(f"{a} → {b}" for a, b in (detail.get("finals") or {}).items())
        return {"Severity": f["severity"], "New": "NEW" if f["is_new"] else "", "Area": AREAS.get(f["area"], f["area"]),
                "Problem": f["message"], "URL": f["url"] or "", "Examples": note}

    ui.table([row(f) for f in shown], "No problems found." if not view["findings"] else "No findings match this filter.")
    if view["resolved"]:
        with st.expander(f"{len(view['resolved'])} problem(s) fixed since the previous scan"):
            for f in view["resolved"]:
                st.markdown(f"✓ {ui.md(f['message'])} {ui.md(f['url'] or '')}")
    if len(view["history"]) > 1:
        st.markdown("**History**")
        h = pd.DataFrame(view["history"])
        h["at"] = pd.to_datetime(h["at"], format="ISO8601")
        st.line_chart(h, x="at", y=["errors", "warnings"], color=["#e11d48", "#d97706"])
