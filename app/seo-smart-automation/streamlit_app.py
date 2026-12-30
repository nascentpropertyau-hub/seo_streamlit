"""SEO Smart Automation System, Streamlit edition.  Run:  streamlit run streamlit_app.py"""
from pathlib import Path

import streamlit as st

from st_app import api
from st_app.bootstrap import backend, database_is_temporary

st.set_page_config(page_title="SEO Smart Automation", page_icon="📈", layout="wide")
backend()       # settings, database and API are ready before any page is imported

from st_app import assistant, theme, ui  # noqa: E402
from st_app.views import admin, dashboard, groups, login, notifications, reports, tasks  # noqa: E402

if "user" not in st.session_state:
    login.render()
    st.stop()

# Re-read the account on every run: a disabled user or a changed role takes effect immediately.
st.session_state["user"] = ui.load(api.get, "/auth/me")
me = ui.user()
unread = ui.load(api.get, "/notifications", unread_only=True)["unread"]


def page(render, title, icon, path, default=False):
    return st.Page(render, title=title, icon=icon, url_path=path, default=default)


menu = [
    page(dashboard.render, "Home", ":material/home:", "dashboard", default=True),
    page(groups.audit_page, "Audit", ":material/search:", "audit"),
    page(groups.rankings_page, "Rankings", ":material/trending_up:", "rankings"),
    page(groups.backlinks_page, "Backlinks", ":material/link:", "backlinks"),
    page(tasks.render, "Tasks", ":material/task_alt:", "tasks"),
    page(reports.render, "Reports", ":material/description:", "reports"),
]
# Reached from the bell and the account menu, so they are not in the left menu.
bell = page(notifications.render, "Notifications", ":material/notifications:", "notifications")
settings = page(admin.render, "Administration", ":material/admin_panel_settings:", "admin")
current = st.navigation(menu + [bell] + ([settings] if ui.is_staff() else []), position="hidden")

st.logo(str(Path(__file__).parent / "st_app" / "assets" / "logo.webp"), size="large")
st.html(theme.CSS)
with st.sidebar:
    ui.client_selector()
    for item in menu:
        with st.container(key="nav_active" if item.url_path == current.url_path else f"nav_{item.title.lower()}"):
            st.page_link(item, width="stretch")
    theme.switch()

with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
    if st.button("Assistant", key="chat_toggle", icon=":material/chat:",
                 type="primary" if st.session_state.get("chat_open") else "secondary"):
        st.session_state["chat_open"] = not st.session_state.get("chat_open", False)
        st.rerun()
    if st.button(f"{unread} new" if unread else "Alerts", key="bell", icon=":material/notifications:",
                 help="Notifications"):
        st.switch_page(bell)
    with st.popover(ui.md(me["name"]), icon=":material/account_circle:"):
        st.caption(ui.md(me["role"]))
        if ui.is_staff():
            st.page_link(settings, width="stretch")
        if st.button("Log out", width="stretch"):
            api.logout()
            if st.user.get("is_logged_in"):
                st.logout()      # also forget Google, or it would sign straight in again
            st.rerun()
        if database_is_temporary() and me["role"] == "admin":
            st.caption("⚠️ Data is in a local SQLite file. On Streamlit Cloud it is lost on restart; set DATABASE_URL.")
if st.session_state.get("chat_open"):
    main, side = st.columns([2, 1], gap="medium")
    with side:       # drawn first, so a page that stops early still has its assistant
        assistant.panel(current.title)
    with main:
        ui.show_flash()
        current.run()
else:
    ui.show_flash()
    current.run()
