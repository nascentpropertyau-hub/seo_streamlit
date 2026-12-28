import streamlit as st

from st_app import api, ui

PAGE = 25
ICON = {"lost": "🔴", "recovered": "🟢", "live": "✅", "changed": "🟠", "broken_destination": "⚠️", "tech_issue": "🛠️",
        "task_assigned": "📝", "task_due_soon": "⏰", "task_overdue": "⏳", "task_update": "🔄", "rank_drop": "📉", "rank_up": "📈"}


def _target(kind: str) -> str:
    if kind.startswith("task_"):
        return "Task Management"
    if kind == "tech_issue":
        return "Technical SEO"
    return "Keyword Tracking" if kind.startswith("rank_") else "Backlink Management"


def render() -> None:
    st.title("Notifications")
    prefs = ui.load(api.get, "/notifications/preferences")
    with st.container(border=True):
        st.markdown("**E-mail notifications**")
        st.caption(ui.md(f"Unread alerts are e-mailed to {prefs['email']} in one digest.") if prefs["email_available"]
                   else "E-mail is not set up on this server. In-app alerts work regardless.")
        on = st.toggle("Send me e-mail", value=prefs["email_digest"], disabled=not prefs["email_available"] and not prefs["email_digest"])
        if on != prefs["email_digest"]:
            ui.attempt(lambda: api.put("/notifications/preferences", {"email_digest": on}), "E-mail preference saved.")
        if ui.user()["role"] == "admin" and st.button("Send digests now"):
            try:
                r = api.post("/notifications/digest/run")
            except api.ApiError as exc:
                ui.fail(exc)
            else:
                st.success(ui.md(f"Skipped: {r['skipped']}" if r.get("skipped") else f"Digest run: {r['sent']} sent, {r['failed']} failed."))

    cols = st.columns(3)
    unread_only = cols[1].checkbox("Unread only", key="n_unread")
    page = int(cols[2].number_input("Page", min_value=1, value=1, key="n_page"))
    kinds = ui.load(api.get, "/notifications/history", limit=1)["kinds"]
    kind = cols[0].selectbox("Type", [""] + kinds, format_func=lambda k: ui.label(k) or "All types", key="n_kind")
    data = ui.load(api.get, "/notifications/history", kind=kind, unread_only=unread_only, limit=PAGE, offset=(page - 1) * PAGE)
    pages = max(1, -(-data["total"] // PAGE))
    st.caption(f"{data['total']} shown · {data['unread']} unread · page {page} of {pages}")
    if data["unread"] and st.button("Mark all read"):
        ui.attempt(lambda: api.post("/notifications/read", {}))
    if not data["items"]:
        st.info("Nothing here.")
    for n in data["items"]:
        cols = st.columns([6, 1])
        title = ui.md(n["title"]) if n["is_read"] else f"**{ui.md(n['title'])}**"
        cols[0].markdown(f"{ICON.get(n['kind'], '•')} {title}  \n{ui.md(n['message'])}  \n"
                         f":gray[{ui.md(ui.when(n['created_at']))} · see {_target(n['kind'])}]")
        if not n["is_read"] and cols[1].button("Mark read", key=f"read_{n['id']}"):
            ui.attempt(lambda: api.post("/notifications/read", {"ids": [n["id"]]}))
