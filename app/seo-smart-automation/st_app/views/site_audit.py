"""The 10 audit modules: search, filter, sort, paginate, export and image preview."""
import io

import pandas as pd
import streamlit as st
from PIL import Image

from app.services.audit.site_tables import MODULES, crawl_site
from app.services.safe_fetcher import fetch
from st_app import ui

FILTERS = ("Status", "Status Code", "Link Type", "Canonical Status", "Indexability", "Occurrences")


def _preview(row) -> None:
    src = row["Image URL"]
    st.markdown("**Image preview**")
    try:
        res = fetch(src, timeout=10.0, retries=0, max_bytes=5 * 1024 * 1024)
        if res.status_code >= 400:
            raise ValueError(f"HTTP {res.status_code}")
        if src.lower().split("?")[0].endswith(".svg"):
            st.image(res.body.decode("utf-8"))
            st.caption("SVG image (scalable)")
        else:
            img = Image.open(io.BytesIO(res.body))
            st.image(img)
            st.caption(f"Dimensions: {img.width} × {img.height} px")
    except Exception as exc:  # any unreadable image gets the same message
        st.error(ui.md(f"This image could not be loaded ({exc})."))
    st.code(src, language=None)
    alt = row.get("Image Alt Text", row.get("Alt Text"))
    if alt == "(missing)":
        st.warning("Alt text is missing.")
    else:
        st.text(f"Alt text: {alt}")


def _show(name: str, rows: list) -> None:
    if not rows:
        st.info("Nothing found for this module.")
        return
    df = pd.DataFrame(rows)
    a, b, c, d = st.columns([3, 2, 2, 1])
    query = a.text_input("Search", key=f"q_{name}")
    if query:
        df = df[df.astype(str).apply(lambda s: s.str.contains(query, case=False, regex=False)).any(axis=1)]
    field = next((f for f in FILTERS if f in df.columns), None)
    if field:
        picked = b.multiselect(field, sorted(df[field].unique(), key=str), key=f"f_{name}")
        if picked:
            df = df[df[field].isin(picked)]
    order = c.selectbox("Sort by", ["Crawl order", *df.columns], key=f"s_{name}")
    desc = d.toggle("Desc", key=f"d_{name}")
    if order != "Crawl order":
        df = df.sort_values(order, ascending=not desc, kind="stable")
    # Stop spreadsheet programs running crawled text as a formula.
    safe = df.apply(lambda s: s.map(lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" else v))
    st.download_button("Export CSV", safe.to_csv(index=False).encode("utf-8-sig"),
                       f"{name.lower().replace(' ', '_')}.csv", "text/csv", key=f"c_{name}")
    size = 50
    last = max(1, -(-len(df) // size))
    page = st.number_input(f"Page (of {last})", 1, last, 1, key=f"p_{name}_{last}")
    view = df.iloc[(page - 1) * size: page * size].reset_index(drop=True)
    st.caption(f"{len(df)} rows")
    if view.empty:
        st.info("No rows match the search or filter.")
        return
    images = name in ("Image Alt Text", "Broken Images")
    config = {col: st.column_config.ImageColumn(col) for col in ("Image View", "Image Preview")}
    config["Image Size"] = st.column_config.NumberColumn("Image Size", format="%.1f KB")
    if not images:
        st.dataframe(view, hide_index=True, column_config=config)
        return
    left, right = st.columns([3, 2])
    with left:
        st.caption("Tick a row to preview the image on the right.")
        event = st.dataframe(view, hide_index=True, column_config=config, on_select="rerun",
                             selection_mode="single-row", key=f"t_{name}_{page}_{query}_{order}_{desc}")
    with right:
        chosen = event.selection.rows
        if chosen and chosen[0] < len(view):
            _preview(view.iloc[chosen[0]])


def render() -> None:
    st.subheader("Full Site Audit")
    with st.form("site_audit"):
        url = st.text_input("Website link to crawl", placeholder="https://example.com")
        limit = st.number_input("Maximum pages", 1, 500, 50)
        go = st.form_submit_button("Start crawl", type="primary")
    if go:
        st.session_state.pop("site_audit_result", None)
        bar = st.progress(0.0, "Starting...")
        try:
            st.session_state["site_audit_result"] = crawl_site(
                url, int(limit), progress=lambda n, m, u: bar.progress(min(n / m, 1.0), f"{n} pages: {u[:90]}"))
        except ValueError as exc:
            st.error(ui.md(exc))
        bar.empty()
    result = st.session_state.get("site_audit_result")
    if not result:
        st.info("Enter a link and start a crawl to see the 10 audit tables.")
        return
    st.success(f"Crawled {result['pages']} pages. {result['skipped']} skipped by robots.txt, "
               f"{result['left']} still queued, {result['checks']} extra URLs checked.")
    name = st.radio("Module", MODULES, horizontal=True)
    _show(name, result["tables"][name])
