"""Technical SEO: which pages Google shows for a website (site: search through SerpApi)."""
import re

import pandas as pd
import streamlit as st

from app.services.keywords import dataforseo as dfs
from app.services.keywords.serpapi import SerpApiClient
from st_app import ui


def render() -> None:
    st.subheader("Google Index Check")
    client = dfs.get_client()
    if not isinstance(client, SerpApiClient):
        st.warning("SerpApi key is not configured. Add SERPAPI_API_KEY in the app secrets, then reboot the app.")
        return
    with st.form("index_check"):
        domain = st.text_input("Website", placeholder="example.com")
        pages = st.number_input("Result pages to read (10 results each, 1 search per page)", 1, 10, 1)
        go = st.form_submit_button("Check index", type="primary")
    if go:
        st.session_state.pop("index_result", None)
        host = re.sub(r"^https?://", "", domain.strip().lower()).split("/")[0]
        if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
            st.error("Enter a website such as example.com.")
        else:
            try:
                with st.spinner("Searching Google..."):
                    st.session_state["index_result"] = (host, *client.search(f"site:{host}", pages=int(pages)))
            except dfs.DataForSEOError as exc:
                st.error(ui.md(exc))
    if "index_result" not in st.session_state:
        return
    host, rows, total = st.session_state["index_result"]
    if not rows:
        st.warning(f"Google showed no results for site:{host}.")
        return
    estimate = f" Google's rough estimate of all results: {total:,}." if isinstance(total, int) else ""
    st.success(f"{len(rows)} results listed for {host}.{estimate}")
    st.caption("A site: search is a quick sample, not a full index report. A page missing here may still be "
               "indexed. Use Google Search Console for exact figures.")
    frame = pd.DataFrame([{"URL": r["link"], "Title": r.get("title", "")} for r in rows])
    frame.index += 1
    st.dataframe(frame, width="stretch", column_config={"URL": st.column_config.LinkColumn("URL")})
