from datetime import date

import pandas as pd
import streamlit as st

from st_app import api, ui

FILTERS = {"open": "Open", "overdue": "Overdue", "due_today": "Due today", "in_progress": "In progress",
           "pending": "Pending", "completed": "Completed", "failed": "Failed", "all": "All"}


def _due(t: dict) -> str:
    if t["status"] == "completed":
        return f"Done {ui.when(t['completed_at'], True) if t['completed_at'] else ''}"
    if t["status"] == "failed":
        return "Failed"
    if t["is_overdue"]:
        return f"{t['days_late'] or 0} day(s) late"
    if not t["deadline"]:
        return "No deadline"
    return "Due today" if t["days_left"] == 0 else f"In {t['days_left']} day(s)"


def _rows(tasks: list[dict]) -> list[dict]:
    return [{"Task": t["title"] + (" (DEMO)" if t["is_demo"] else ""), "Client": t["client_name"] or "No client", "Type": t["task_type"],
             "Assignee": t["assignee_name"] or "Unassigned", "Priority": t["priority"], "Deadline": t["deadline"] or "",
             "When": _due(t), "Status": ui.label(t["status"])} for t in tasks]


def _dashboard(meta: dict) -> None:
    cols = st.columns(2)
    employee = None
    if ui.is_staff():
        with cols[0]:
            employee = ui.pick("Employee", ui.options(meta["assignees"]), "td_emp", none="Me")
    days = cols[1].selectbox("Period", [7, 30, 90], index=1, format_func=lambda n: f"Last {n} days", key="td_days")
    d = ui.load(api.get, "/tasks/dashboard", employee_id=employee, days=days)
    s, w = d["stats"], d["work"]
    st.caption(ui.md(f"Showing {d['employee']['name']}"))
    ui.metrics([("Open tasks", s["open"], f"{s['in_progress']} in progress"),
                ("Due today", s["due_today"], f"{s['due_soon']} more in the next 3 days"), ("Overdue", s["overdue"]),
                (f"Completed ({d['days']}d)", s["completed"], f"{s['failed']} failed"),
                ("Finished on time", None if s["on_time_pct"] is None else f"{s['on_time_pct']}%")], per_row=5)
    st.markdown("**Work recorded in the other modules**")
    ui.metrics([("Backlinks submitted", w["backlinks_submitted"]), ("Backlinks live (now)", w["backlinks_live"]),
                ("Backlinks lost (now)", w["backlinks_lost"]), ("Audits run", w["audits_run"]),
                ("Rank checks", w["rank_checks"]), ("Technical scans", w["tech_scans"])], per_row=6)
    left, right = st.columns(2)
    with left:
        st.markdown("**Overdue**")
        ui.table(_rows(d["overdue"]), "Nothing overdue.")
    with right:
        st.markdown("**Due in the next 7 days**")
        ui.table(_rows(d["upcoming"]), "Nothing due this week.")
        if d["no_deadline"]:
            st.caption(f"{d['no_deadline']} open task(s) without a deadline")
    st.markdown("**Tasks completed per day (last 14 days)**")
    st.bar_chart(pd.DataFrame(d["trend"]), x="date", y="completed")


def _new_task(meta: dict) -> None:
    with st.expander("New task"), st.form("new_task", clear_on_submit=False):
        title = st.text_input("What needs to be done?", key="nt_title", max_chars=300)
        description = st.text_area("Details (optional)", key="nt_desc")
        cols = st.columns(5)
        kind = cols[0].selectbox("Type", meta["types"], index=meta["types"].index("general") if "general" in meta["types"] else 0)
        priority = cols[1].selectbox("Priority", meta["priorities"], index=meta["priorities"].index("normal"))
        with cols[2]:
            choices = ui.options(meta["clients"])
            chosen = ui.client(choices)
            st.session_state.setdefault(f"nt_client_{chosen}", chosen)
            client_id = ui.pick("Client", choices, f"nt_client_{chosen}", none="None")
        people = {"me": "Me"}
        if meta["can_assign_others"]:
            people["none"] = "Unassigned"
            people.update({p["id"]: p["name"] for p in meta["assignees"] if p["id"] != ui.user()["id"]})
        with cols[3]:
            who = ui.pick("Assign to", people, "nt_who", disabled=not meta["can_assign_others"])
        deadline = cols[4].date_input("Deadline", value=None, min_value=date.fromisoformat(meta["today"]), key="nt_due")
        if st.form_submit_button("Create task", type="primary"):
            body = {"title": title, "description": description or None, "task_type": kind, "priority": priority,
                    "client_id": client_id, "deadline": deadline and deadline.isoformat()}
            if who != "me":
                body["assigned_to"] = None if who == "none" else who
            try:
                created = api.post("/tasks", body)
            except api.ApiError as exc:
                ui.fail(exc)
                return
            for key in ("nt_title", "nt_desc", "nt_due"):
                st.session_state.pop(key, None)
            st.session_state["task_pick"] = created["id"]
            ui.flash("Task created.")
            st.rerun()


def _board(meta: dict) -> None:
    _new_task(meta)
    cols = st.columns(4)
    which = cols[0].selectbox("Show", list(FILTERS), format_func=FILTERS.get, key="tf_status")
    q = cols[1].text_input("Search title", key="tf_q", max_chars=80)
    client_id = ui.client(ui.options(meta["clients"]))
    assignee = None
    if ui.is_staff():
        with cols[2]:
            assignee = ui.pick("Assignee", ui.options(meta["assignees"]), "tf_who", none="Everyone")
    kind = cols[3].selectbox("Type", [""] + meta["types"], format_func=lambda t: t or "All types", key="tf_type")
    params = {"client_id": client_id, "assignee": assignee, "task_type": kind, "q": q}
    if which == "due_today":
        params["due"] = "today"
    elif which != "all":
        params["status"] = which
    data = ui.load(api.get, "/tasks", **params)
    c = data["counts"]
    st.caption(" · ".join(f"{name}: {c.get(key, 0)}" for key, name in FILTERS.items()))
    ui.table(_rows(data["items"]), "No tasks match. Try the All filter.")
    names = {t["id"]: f"{t['title']} · {t['assignee_name'] or 'Unassigned'}" for t in data["items"]}
    current = st.session_state.get("task_pick")
    if current and current not in names:       # keep a task open after its status moves it out of the filter
        try:
            names[current] = api.get(f"/tasks/{current}")["title"]
        except api.ApiError:
            st.session_state.pop("task_pick")
    if names:
        chosen = ui.pick("Open a task", names, "task_pick", none="Select a task")
        if chosen:
            _detail(ui.load(api.get, f"/tasks/{chosen}"), meta)


def _describe(e: dict) -> str:
    d, kind = e["detail"] or {}, e["event"]
    if kind == "created":
        return "created the task" + (f" for {d['assigned_to']}" if d.get("assigned_to") else "")
    if kind == "assigned":
        return f"reassigned it from {d.get('from') or 'nobody'} to {d.get('to') or 'nobody'}"
    if kind == "status":
        text = f"changed the status from {ui.label(d.get('from'))} to {ui.label(d.get('to'))}"
        if d.get("to") == "completed":
            text += " (on time)" if d.get("on_time") else " (after the deadline)"
        return text + (f": “{d['note']}”" if d.get("note") else "")
    if kind == "deadline":
        return f"moved the deadline from {d.get('from') or 'none'} to {d.get('to') or 'none'}"
    if kind == "edited":
        return "edited " + ", ".join(ui.label(x) for x in d.get("fields") or [])
    if kind == "comment":
        return f"commented: {d.get('text')}"
    if kind == "overdue":
        return f"alert sent: {d.get('days_late')} day(s) past the deadline of {d.get('deadline')}"
    return kind


def _detail(t: dict, meta: dict) -> None:
    tid = t["id"]
    with st.container(border=True):
        st.subheader(ui.md(t["title"]))
        st.caption(f"{ui.label(t['status'])} · {t['priority']} · {t['task_type']}" + (" · OVERDUE" if t["is_overdue"] else ""))
        if t["description"]:
            st.markdown(ui.md(t["description"]))
        st.markdown(ui.md(f"Client: {t['client_name'] or '—'} · Assigned to: {t['assignee_name'] or 'Unassigned'} · "
                          f"Created by: {t['creator_name'] or '—'} · Deadline: {t['deadline'] or 'none'} ({_due(t)})"))
        if t["can_change_status"]:
            action = {"in_progress": "Start" if t["status"] == "pending" else "Reopen", "completed": "Mark complete", "pending": "Back to pending"}
            cols = st.columns(4)
            for i, status in enumerate(meta["transitions"].get(t["status"], [])):
                with cols[i % 4]:
                    if status == "failed":
                        with st.popover("Mark failed"):
                            note = st.text_area("Why did it fail? (required)", key=f"fail_{tid}")
                            if st.button("Confirm failed", key=f"failok_{tid}"):
                                ui.attempt(lambda: api.post(f"/tasks/{tid}/status", {"status": "failed", "note": note}))
                    elif st.button(action.get(status, ui.label(status)), key=f"ts_{status}_{tid}"):
                        ui.attempt(lambda: api.post(f"/tasks/{tid}/status", {"status": status}))
        if t["can_edit"]:
            with st.expander("Edit"), st.form(f"edit_{tid}"):
                title = st.text_input("Title", t["title"], max_chars=300)
                description = st.text_area("Description", t["description"] or "")
                priority = st.selectbox("Priority", meta["priorities"], index=meta["priorities"].index(t["priority"]))
                deadline = st.date_input("Deadline", date.fromisoformat(t["deadline"]) if t["deadline"] else None)
                who = t["assigned_to"]
                if t["can_reassign"]:
                    people = [None] + [p["id"] for p in meta["assignees"]]
                    names = ui.options(meta["assignees"])
                    if who and who not in people:
                        people.append(who)
                        names[who] = f"{t['assignee_name']} (disabled)"
                    who = st.selectbox("Assignee", people, index=people.index(who), format_func=lambda i: names.get(i, "Unassigned"))
                if st.form_submit_button("Save"):
                    new = {"title": title, "description": description, "priority": priority, "deadline": deadline and deadline.isoformat()}
                    if t["can_reassign"]:
                        new["assigned_to"] = who
                    # send only what changed, so unchanged fields are not re-validated or logged
                    changes = {k: v for k, v in new.items() if v != t[k] and not (k == "description" and v == (t[k] or ""))}
                    ui.attempt(lambda: api.patch(f"/tasks/{tid}", changes), "Task saved.")
        if t["can_delete"]:
            with st.popover("Delete"):
                st.write("Delete this task and its history?")
                if st.button("Delete permanently", key=f"tdel_{tid}"):
                    try:
                        api.delete(f"/tasks/{tid}")
                    except api.ApiError as exc:
                        ui.fail(exc)
                    else:
                        st.session_state.pop("task_pick", None)
                        ui.flash("Task deleted.")
                        st.rerun()
        st.markdown("**Activity**")
        for e in t["events"]:
            st.markdown(f"- **{ui.md(e['by'])}** {ui.md(_describe(e))} · {ui.md(ui.when(e['at']))}")
        with st.form(f"comment_{tid}", clear_on_submit=True):
            text = st.text_input("Add a comment", max_chars=2000)
            if st.form_submit_button("Post") and text.strip():
                ui.attempt(lambda: api.post(f"/tasks/{tid}/comments", {"text": text}))


def _team() -> None:
    days = st.selectbox("Period", [7, 30, 90], index=1, format_func=lambda n: f"Last {n} days", key="team_days")
    if ui.user()["role"] == "admin" and st.button("Run deadline check now"):
        try:
            r = api.post("/tasks/check-overdue")
        except api.ApiError as exc:
            ui.fail(exc)
        else:
            st.success(f"Deadline check done: {r['overdue']} overdue alert(s) and {r['due_soon']} reminder(s) sent.")
    d = ui.load(api.get, "/tasks/team", days=days)
    if d["unassigned_open"]:
        st.warning(f"{d['unassigned_open']} open task(s) not assigned to anyone")
    ui.table([{"Employee": m["name"], "Open": m["open"], "Overdue": m["overdue"], "Due today": m["due_today"], "Due soon": m["due_soon"],
               "Completed": m["completed"], "On time %": m["on_time_pct"], "Failed": m["failed"],
               "Backlinks submitted": m["backlinks_submitted"], "Live": m["backlinks_live"], "Lost": m["backlinks_lost"],
               "Audits": m["audits_run"], "Rank checks": m["rank_checks"]} for m in d["members"]], "No active employees yet.")


def render() -> None:
    st.title("Task Management")
    st.caption("A task is overdue when it is still open after its deadline day.")
    meta = ui.load(api.get, "/tasks/meta")
    tabs = ui.tabs(["My dashboard", "Tasks"] + (["Team"] if ui.is_staff() else []), "task_tabs")
    with tabs[0]:
        _dashboard(meta)
    with tabs[1]:
        _board(meta)
    if len(tabs) > 2:
        with tabs[2]:
            _team()
