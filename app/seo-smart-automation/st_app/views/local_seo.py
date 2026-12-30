"""Local SEO: Google Maps ranking and business profile check (SerpApi)."""
import pandas as pd
import streamlit as st

from app.services.keywords import dataforseo as dfs
from app.services.keywords import maps
from app.services.keywords.serpapi import SerpApiClient
from st_app import ui


def _place_picker(client) -> tuple[float, float] | None:
    """Choose where the search is made from. Looking up a place name is free."""
    st.subheader("Search location")
    q = st.text_input("Search a city or suburb", placeholder="Sydney", max_chars=60)
    if len(q.strip()) >= 2:
        if st.session_state.get("local_q") != q.strip():
            try:
                rows = client._get("/locations.json", {"q": q.strip(), "limit": 10})
            except dfs.DataForSEOError as exc:
                st.error(ui.md(exc))
                return None
            st.session_state["local_q"] = q.strip()
            st.session_state["local_places"] = {r["canonical_name"]: r["gps"] for r in rows
                                                if r.get("canonical_name") and len(r.get("gps") or []) == 2}
        found = st.session_state.get("local_places") or {}
        if found:
            name = st.selectbox("Matching places", list(found))
            lng, lat = found[name]      # SerpApi lists longitude first
            return float(lat), float(lng)
        st.info("No place found. Enter the coordinates below.")
    with st.expander("Or enter coordinates"):
        cols = st.columns(2)
        lat = cols[0].number_input("Latitude", -90.0, 90.0, value=None, format="%.6f")
        lng = cols[1].number_input("Longitude", -180.0, 180.0, value=None, format="%.6f")
    return (lat, lng) if lat is not None and lng is not None else None


def _ranking(client, point, name: str, website: str) -> None:
    with st.form("local_rank"):
        keyword = st.text_input("Search phrase", placeholder="custom home builder")
        pages = st.number_input("Result pages (20 businesses each, 1 search per page)", 1, 5, 1)
        go = st.form_submit_button("Check local ranking", type="primary")
    if go:
        st.session_state.pop("local_rank_result", None)
        if not (point and name and keyword.strip()):
            st.error("Choose a location and enter your business name and a search phrase.")
        else:
            try:
                with st.spinner("Searching Google Maps..."):
                    found = maps.places(client, keyword.strip(), *point, pages=int(pages))
                st.session_state["local_rank_result"] = (keyword.strip(), maps.ranking_rows(found, name, website))
            except dfs.DataForSEOError as exc:
                st.error(ui.md(exc))
    if "local_rank_result" not in st.session_state:
        return
    keyword, rows = st.session_state["local_rank_result"]
    if not rows:
        st.warning("Google Maps showed no businesses for this search.")
        return
    mine = next((r for r in rows if r["Yours"]), None)
    if mine:
        st.success(ui.md(f"{mine['Business']} is at position {mine['Position']} for “{keyword}”."))
    else:
        st.warning(f"Your business was not found in the first {len(rows)} results.")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def _profile(client, point, name: str, website: str) -> None:
    st.caption("Looks up your listing on Google Maps and flags missing details. Uses 1 search.")
    if st.button("Check business profile", type="primary"):
        st.session_state.pop("local_profile", None)
        if not (point and name):
            st.error("Choose a location and enter your business name.")
        else:
            try:
                with st.spinner("Looking up the business..."):
                    found = maps.places(client, name, *point)
                st.session_state["local_profile"] = [p for p in found if maps.is_business(p, name, website)]
            except dfs.DataForSEOError as exc:
                st.error(ui.md(exc))
    if "local_profile" not in st.session_state:
        return
    matches = st.session_state["local_profile"]
    if not matches:
        st.warning("No matching listing found. Use the name exactly as shown on Google, or add your website.")
        return
    labels = [f"{p.get('title', '')} · {p.get('address', 'no address')}" for p in matches]
    index = st.selectbox("Listing", range(len(matches)), format_func=labels.__getitem__) if len(matches) > 1 else 0
    st.dataframe(pd.DataFrame(maps.profile_checks(matches[index])), hide_index=True, width="stretch")
    st.caption("“Missing” means Google Maps did not return the detail in this search. Confirm it in your "
               "Google Business Profile. Service-area businesses may hide their address on purpose.")


def render() -> None:
    st.title("Local SEO")
    client = dfs.get_client()
    if not isinstance(client, SerpApiClient):
        st.warning("SerpApi key is not configured. Add SERPAPI_API_KEY in the app secrets, then reboot the app.")
        return
    name = st.text_input("Business name (as shown on Google)", key="local_name").strip()
    website = st.text_input("Website (optional, helps to find your listing)", key="local_site").strip()
    point = _place_picker(client)
    ranking, profile = st.tabs(["Local map ranking", "Business profile check"])
    with ranking:
        _ranking(client, point, name, website)
    with profile:
        _profile(client, point, name, website)
