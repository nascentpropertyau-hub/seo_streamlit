import altair as alt
import pandas as pd
import streamlit as st

from st_app import api, theme, ui


def render() -> None:
    theme.hero()
    st.title("Dashboard")
    st.caption("Stay on top of your clients, monitor progress, and track status.")
    cols = st.columns(4)
    with cols[0]:
        client_id = ui.pick("Client", ui.options(ui.load(api.get, "/clients")), "dash_client", none="All clients")
    employee_id = None
    if ui.is_staff():
        with cols[1]:
            employee_id = ui.pick("Employee", ui.options(ui.load(api.get, "/users")), "dash_emp", none="All employees")
    date_from = cols[2].date_input("From", value=None, key="dash_from")
    date_to = cols[3].date_input("To", value=None, key="dash_to")
    demo = st.session_state.get("dash_demo", False)

    d = ui.load(api.get, "/dashboard/summary", client_id=client_id, employee_id=employee_id,
                date_from=date_from and date_from.isoformat(), date_to=date_to and date_to.isoformat(), include_demo=demo)
    if d["demo"]["exists"]:
        st.checkbox("Show demo data", key="dash_demo")
    if demo:
        st.warning("Demo data is included in these numbers.")
    t = d["totals"]
    if not any(t.values()):
        st.info("No live data yet. Add clients and websites to get started.")
    ui.metrics([
        ("Websites managed", t["websites"]), ("Backlinks submitted", t["backlinks_submitted"], "Submitted + live + lost"),
        ("Live backlinks", t["backlinks_live"]), ("Lost backlinks", t["backlinks_lost"]),
        ("Failed submissions", t["failed_submissions"], "Failed + rejected"), ("Pending tasks", t["tasks_pending"]),
        ("Completed tasks", t["tasks_completed"]), ("Overdue tasks", t["tasks_overdue"]),
        ("Average keyword ranking", d["avg_keyword_ranking"], "See Keyword Tracking for positions"),
        ("Websites with SEO errors", d["websites_with_errors"], "Needs a completed audit of a saved website"),
    ])
    left, right = st.columns([2, 1])
    with left:
        st.subheader("Backlinks by status")
        if any(x["count"] for x in d["backlink_status"]):
            st.bar_chart(pd.DataFrame({"status": [ui.label(x["status"]) for x in d["backlink_status"]],
                                       "count": [x["count"] for x in d["backlink_status"]]}), x="status", y="count")
        else:
            st.caption("No backlink records yet.")
    with right:
        st.subheader("Tasks")
        pie = [{"status": k, "tasks": v} for k, v in d["task_status"].items() if v]
        if pie:
            st.altair_chart(alt.Chart(pd.DataFrame(pie)).mark_arc(innerRadius=50).encode(
                theta="tasks:Q", color="status:N", tooltip=["status", "tasks"]))
        else:
            st.caption("No tasks.")
    st.subheader("Backlinks created per month")
    if d["backlinks_by_month"]:
        st.line_chart(pd.DataFrame(d["backlinks_by_month"]), x="month", y="count")
    else:
        st.caption("No backlink records in this range.")
    left, right = st.columns(2)
    with left:
        st.subheader("Recent activities")
        ui.table([{"Activity": a["text"] + (" (DEMO)" if a["demo"] else ""), "Date": ui.when(a["at"], True)}
                  for a in d["recent_activities"]], "Nothing yet.")
    with right:
        st.subheader("Upcoming tasks")
        ui.table([{"Task": x["title"] + (" (DEMO)" if x["demo"] else ""), "Client": x["client"] or "-",
                   "Due": x["deadline"], "Status": ui.label(x["status"])} for x in d["upcoming_tasks"]], "No upcoming tasks.")
