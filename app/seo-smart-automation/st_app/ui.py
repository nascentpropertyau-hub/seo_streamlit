"""Small shared pieces: safe text, messages, tables, dates."""
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from st_app import api


def md(text) -> str:
    """Escape text that comes from users or crawled websites, so it is shown literally
    (no links, images or formatting)."""
    return re.sub(r"([\\`*_{}\[\]()<>#+\-.!|~:$])", r"\\\1", "" if text is None else str(text)).replace("\n", "  \n")


def label(value) -> str:
    return str(value or "").replace("_", " ")


def when(value, date_only=False) -> str:
    if not value:
        return "—"
    d = datetime.fromisoformat(str(value).replace(" UTC", "+00:00").replace("Z", "+00:00"))
    if d.tzinfo is None:        # SQLite returns UTC without saying so
        d = d.replace(tzinfo=timezone.utc)
    try:
        d = d.astimezone(ZoneInfo(st.context.timezone))
    except Exception:  # noqa: BLE001  browser did not report a usable time zone
        pass
    return d.strftime("%d %b %Y" if date_only else "%d %b %Y, %H:%M")


def flash(message: str, kind: str = "success") -> None:
    """A message that survives the next rerun."""
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    kind, message = st.session_state.pop("flash", (None, None))
    if kind:
        getattr(st, kind)(md(message))


def fail(exc: api.ApiError) -> None:
    st.error(md(exc.message))


def attempt(fn, success: str | None = None) -> None:
    """Run an action, then refresh the page. Errors are shown in place."""
    try:
        fn()
    except api.ApiError as exc:
        fail(exc)
        return
    if success:
        flash(success)
    st.rerun()


def load(fn, *args, **kwargs):
    """Read data; on an error show it and stop drawing the page."""
    try:
        return fn(*args, **kwargs)
    except api.ApiError as exc:
        fail(exc)
        st.stop()


def table(rows: list[dict], empty: str = "Nothing to show yet.") -> None:
    if not rows:
        st.caption(empty)
        return
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def metrics(items: list[tuple], per_row: int = 4) -> None:
    for start in range(0, len(items), per_row):
        cols = st.columns(per_row)
        for col, (name, value, *help_) in zip(cols, items[start:start + per_row]):
            col.metric(name, "No data" if value is None else value, help=help_[0] if help_ else None, border=True)


def options(rows: list[dict], name: str = "name") -> dict:
    return {r["id"]: r[name] for r in rows}


def pick(title: str, choices: dict, key: str, none: str | None = None, **kwargs):
    """Select box over {id: name}. `none` adds an empty first choice and returns None for it."""
    ids = ([None] if none is not None else []) + list(choices)
    if key in st.session_state and st.session_state[key] not in ids:
        del st.session_state[key]
    return st.selectbox(title, ids, key=key, format_func=lambda i: none if i is None else str(choices[i]), **kwargs)


def user() -> dict:
    return st.session_state["user"]


def tabs(names: list[str], key: str):
    """Tabs that stay on the chosen one after an action reloads the page."""
    return st.tabs(names, key=key, on_change="rerun")


def is_staff() -> bool:
    return user()["role"] in ("admin", "manager")


def client_selector() -> None:
    """The one client choice used by every page. With a single client it is chosen already."""
    clients = options(load(api.get, "/clients"))
    if "client" not in st.session_state and len(clients) == 1:
        st.session_state["client"] = next(iter(clients))
    pick("Client", clients, "client", none="All clients")


def client(clients: dict):
    """The client chosen in the menu, or None for "All clients"."""
    chosen = st.session_state.get("client")
    return chosen if chosen in clients else None
