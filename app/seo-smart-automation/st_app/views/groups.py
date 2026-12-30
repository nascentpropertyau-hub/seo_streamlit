"""Menu entries that hold more than one screen. Only the open tab is drawn."""
import streamlit as st

from st_app import ui
from st_app.views import audit, backlinks, discovery, keywords, local_seo, technical


def _show(title: str, key: str, screens: dict) -> None:
    st.title(title)
    for tab, render in zip(ui.tabs(list(screens), key), screens.values()):
        if tab.open:
            with tab:
                render()


def audit_page() -> None:
    _show("Audit", "audit_tabs", {"Website audit": audit.render, "Technical SEO": technical.render})


def rankings_page() -> None:
    _show("Rankings", "rank_tabs", {"Google search": keywords.render, "Google Maps": local_seo.render})


def backlinks_page() -> None:
    _show("Backlinks", "link_tabs", {"My backlinks": backlinks.render, "Find sites & diversity": discovery.render})
