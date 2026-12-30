from datetime import date, timedelta

import streamlit as st

from st_app import api, ui

FORMATS = {"pdf": "PDF", "xlsx": "Excel", "csv": "CSV (all sections, zip)"}


def _exports(report: dict) -> None:
    rid = report["id"]
    choices = dict(FORMATS)
    choices.update({f"csv:{k}": f"CSV: {s['title']}" for k, s in report["data"]["sections"].items() if s["table"]["rows"]})
    fmt = st.selectbox("Export as", list(choices), format_func=choices.get, key="rep_fmt")
    if st.button("Prepare download"):
        kind, _, section = fmt.partition(":")
        try:
            st.session_state["rep_file"] = (rid, fmt, api.download(f"/reports/{rid}/export", format=kind, section=section or None))
        except api.ApiError as exc:
            ui.fail(exc)
    ready = st.session_state.get("rep_file")
    if ready and ready[:2] == (rid, fmt):
        body, name, mime = ready[2]
        st.download_button(f"Download {name}", body, file_name=name, mime=mime, type="primary", on_click="ignore")


def _show(report: dict) -> None:
    data = report["data"]
    st.subheader(ui.md(report["title"]))
    st.caption(ui.md(f"{report['period_start']} to {report['period_end']} · {', '.join(data['websites']) or 'no websites'} "
                     f"· generated {ui.when(data['generated_at'])}"))
    _exports(report)
    for section in data["sections"].values():
        st.markdown(f"#### {ui.md(section['title'])}")
        if section["note"]:
            st.caption(ui.md(section["note"]))
        ui.metrics([(name, "n/a" if value is None else value) for name, value in section["metrics"]], per_row=5)
        t = section["table"]
        if t["rows"]:
            ui.table([{c: ("—" if v in (None, "") else str(v)) for c, v in zip(t["columns"], row)} for row in t["rows"]])
    if st.session_state["user"]["role"] != "employee" or report["created_by"] == ui.user()["id"]:
        with st.popover("Delete report"):
            st.write("Delete this report? Files you already downloaded are not affected.")
            if st.button("Delete permanently", key=f"rdel_{report['id']}"):
                try:
                    api.delete(f"/reports/{report['id']}")
                except api.ApiError as exc:
                    ui.fail(exc)
                else:
                    st.session_state.pop("rep_pick", None)
                    ui.flash("Report deleted.")
                    st.rerun()


def render() -> None:
    st.title("Reports")
    st.caption("Built only from recorded data. Each report is a saved snapshot, so the exports always match what you see.")
    clients = ui.options(ui.load(api.get, "/clients"))
    sections = {s["key"]: s["title"] for s in ui.load(api.get, "/reports/meta")["sections"]}
    client_id = ui.client(clients)
    if not clients:
        st.info("You are not assigned to any client yet.")
    elif not client_id:
        st.info("Choose a client in the menu to create a report.")
    else:
        with st.form("new_report"):
            cols = st.columns(3)
            start = cols[0].date_input("From", date.today() - timedelta(days=30))
            end = cols[1].date_input("To", date.today())
            title = cols[2].text_input("Title (optional)", max_chars=200, placeholder="Auto-generated")
            picked = st.multiselect("Include", list(sections), default=list(sections), format_func=sections.get)
            if st.form_submit_button("Generate report", type="primary"):
                if not picked:
                    st.error("Choose at least one section.")
                else:
                    try:
                        r = api.post("/reports", {"client_id": client_id, "period_start": start.isoformat(),
                                                  "period_end": end.isoformat(), "sections": picked, "title": title or None})
                    except api.ApiError as exc:
                        ui.fail(exc)
                    else:
                        st.session_state["rep_pick"] = r["id"]
                        ui.flash("Report generated.")
                        st.rerun()
    st.subheader("Saved reports")
    items = [r for r in ui.load(api.get, "/reports") if client_id in (None, r.get("client_id"))]
    if not items:
        st.caption("No reports yet.")
        return
    ui.table([{"Report": r["title"], "Client": r["client_name"], "Period": f"{r['period_start']} → {r['period_end']}",
               "Created": ui.when(r["created_at"]), "By": r["created_by_name"]} for r in items])
    chosen = ui.pick("Open a report", {r["id"]: f"{r['title']} · {ui.when(r['created_at'])}" for r in items}, "rep_pick", none="Select a report")
    if chosen:
        _show(ui.load(api.get, f"/reports/{chosen}"))
