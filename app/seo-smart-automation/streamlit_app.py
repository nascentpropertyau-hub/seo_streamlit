"""SEO Smart Automation System, Streamlit edition.  Run:  streamlit run streamlit_app.py"""
import streamlit as st

from st_app import api
from st_app.bootstrap import backend, database_is_temporary

st.set_page_config(page_title="SEO Smart Automation", page_icon="📈", layout="wide")
backend()       # settings, database and API are ready before any page is imported

from st_app import ui  # noqa: E402
from st_app.views import (admin, audit, backlinks, dashboard, discovery, keywords, local_seo,  # noqa: E402
                          login, notifications, reports, tasks, technical)

if "user" not in st.session_state:
    login.render()
    st.stop()

# Re-read the account on every run: a disabled user or a changed role takes effect immediately.
st.session_state["user"] = ui.load(api.get, "/auth/me")
me = ui.user()
unread = ui.load(api.get, "/notifications", unread_only=True)["unread"]


def page(module, title, icon, path, default=False):
    return st.Page(module.render, title=title, icon=icon, url_path=path, default=default)


pages = [
    page(dashboard, "Dashboard", ":material/dashboard:", "dashboard", default=True),
    page(audit, "Website Audit", ":material/fact_check:", "audit"),
    page(backlinks, "Backlink Management", ":material/link:", "backlinks"),
    page(discovery, "Discovery & Diversity", ":material/explore:", "discovery"),
    page(keywords, "Keyword Tracking", ":material/trending_up:", "keywords"),
    page(local_seo, "Local SEO", ":material/location_on:", "local"),
    page(technical, "Technical SEO", ":material/build:", "technical"),
    page(tasks, "Task Management", ":material/checklist:", "tasks"),
    page(reports, "Reports", ":material/description:", "reports"),
    page(notifications, f"Notifications ({unread})" if unread else "Notifications", ":material/notifications:", "notifications"),
]
if ui.is_staff():
    pages.append(page(admin, "Administration", ":material/admin_panel_settings:", "admin"))

current = st.navigation(pages)
with st.sidebar:
    st.markdown(f"**{ui.md(me['name'])}**  \n{ui.md(me['role'])}")
    if st.button("Log out", width="stretch"):
        api.logout()
        st.rerun()
    if database_is_temporary() and me["role"] == "admin":
        st.caption("⚠️ Data is in a local SQLite file. On Streamlit Cloud it is lost on restart; set DATABASE_URL.")
ui.show_flash()
current.run()
