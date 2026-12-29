"""The 10 audit modules: search, filter, sort, paginate, export and image preview."""
import io
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import pandas as pd
import streamlit as st
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image

from app.core.config import get_settings
from app.services.audit.pagespeed import PageSpeedError, run_pagespeed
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


def _csv(df) -> bytes:
    # Stop spreadsheet programs running crawled text as a formula.
    safe = df.apply(lambda s: s.map(lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" else v))
    return safe.to_csv(index=False).encode("utf-8-sig")


def _file_name(module: str) -> str:
    return f"{module.lower().replace(' ', '_')}.csv"


def _excel_all(tables: dict) -> bytes:
    """One Excel file with a separate tab for every module, all rows (search and filters are ignored)."""
    book = Workbook()
    book.remove(book.active)
    for module in MODULES:
        rows = tables.get(module) or [{"Result": "Nothing found"}]
        columns = list(dict.fromkeys(key for row in rows for key in row))
        sheet = book.create_sheet(module[:31])
        for r, values in enumerate([columns] + [[row.get(c) for c in columns] for row in rows], 1):
            for c, value in enumerate(values, 1):
                if isinstance(value, str):      # Excel rejects control characters and very long text
                    value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32767]
                cell = sheet.cell(r, c, value)
                cell.alignment = Alignment(vertical="top")
                if isinstance(value, str):
                    cell.data_type = "s"        # website text is never run as a formula
        for c, column in enumerate(columns, 1):
            cell = sheet.cell(1, c)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
            longest = max(len(column), *(len(str(row.get(column) or "")) for row in rows))
            sheet.column_dimensions[get_column_letter(c)].width = min(longest + 3, 60)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


SPEED_NAMES = {"lcp_ms": "Largest Contentful Paint (ms)", "inp_ms": "Interaction to Next Paint (ms)",
               "cls": "Cumulative Layout Shift", "fcp_ms": "First Contentful Paint (ms)",
               "ttfb_ms": "Time to First Byte (ms)"}


def _speed(url: str, strategy: str, key: str) -> dict:
    try:
        return run_pagespeed(url, strategy, key)
    except PageSpeedError as exc:
        return {"error": str(exc)}


def _pagespeed() -> None:
    st.subheader("PageSpeed Check (Mobile and Desktop)")
    key = get_settings().pagespeed_api_key
    if key:
        st.success("PageSpeed API key is configured.")
    else:
        st.warning("PageSpeed API key is not configured.")
        st.markdown(
            "1. In [Google Cloud Console](https://console.cloud.google.com/), create or choose a project.\n"
            "2. Enable **PageSpeed Insights API**.\n"
            "3. Open **APIs & Services → Credentials → Create credentials → API key**.\n"
            "4. In Streamlit, open your app's **Settings → Secrets** and add this line at the top:")
        st.code('PAGESPEED_API_KEY = "paste-your-key-here"', language="toml")
        st.markdown("5. Save, then **reboot** the app.")
    with st.form("pagespeed"):
        url = st.text_input("Page to test", placeholder="https://example.com")
        go = st.form_submit_button("Check speed", type="primary", disabled=not key)
    if go:
        st.session_state.pop("speed_result", None)
        url = url.strip()
        if url and "://" not in url:
            url = "https://" + url
        if urlsplit(url).scheme not in ("http", "https") or "." not in (urlsplit(url).hostname or ""):
            st.error("Enter a valid website link.")
        else:
            with st.spinner("Testing mobile and desktop. This can take a minute or more."):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(lambda s: _speed(url, s, key), ("mobile", "desktop")))
            st.session_state["speed_result"] = (url, results)
    if "speed_result" not in st.session_state:
        return
    url, results = st.session_state["speed_result"]
    st.caption(ui.md(url))
    for column, title, res in zip(st.columns(2), ("Mobile", "Desktop"), results):
        with column:
            st.markdown(f"**{title}**")
            if "error" in res:
                st.error(ui.md(res["error"]))
                continue
            st.metric("Performance score", f"{res['score']}/100")
            if res["metrics"]:
                st.dataframe(pd.DataFrame(
                    [{"Metric": SPEED_NAMES.get(k, k), "Value": m["value"],
                      "Rating": m["rating"].replace("_", " "), "Source": m["source"]}
                     for k, m in res["metrics"].items()]), hide_index=True)
            for rec in res["recommendations"]:
                saving = f" (up to {rec['savings_ms']} ms)" if rec["savings_ms"] > 0 else ""
                st.markdown(f"- {ui.md(rec['title'])}{saving}")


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
    st.download_button("Export CSV", _csv(df), _file_name(name), "text/csv", key=f"c_{name}")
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
    _full_site()
    st.divider()
    _pagespeed()


def _full_site() -> None:
    st.subheader("Full Site Audit")
    with st.form("site_audit"):
        url = st.text_input("Website link to crawl", placeholder="https://example.com")
        limit = st.number_input("Maximum pages", 1, 500, 50)
        go = st.form_submit_button("Start crawl", type="primary")
    if go:
        st.session_state.pop("site_audit_result", None)
        bar = st.progress(0.0, "Starting...")
        st.session_state["site_audit_host"] = urlsplit(url if "://" in url else "https://" + url).netloc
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
    host = re.sub(r"[^A-Za-z0-9]+", "_", st.session_state.get("site_audit_host", "site"))
    st.download_button("Download all modules (one Excel file)", _excel_all(result["tables"]),
                       f"site_audit_{host}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="excel_all",
                       type="primary")
    name = st.radio("Module", MODULES, horizontal=True)
    _show(name, result["tables"][name])
