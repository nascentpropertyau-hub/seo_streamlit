"""Calls to the backend. Same endpoints as the React app, without a network in between."""
import re

import streamlit as st

from st_app.bootstrap import backend


class ApiError(Exception):
    def __init__(self, status: int, message: str, detail=None):
        super().__init__(message)
        self.status, self.message, self.detail = status, message, detail


def _error(res) -> ApiError:
    detail = None
    try:
        detail = res.json().get("detail")
    except ValueError:
        pass
    if isinstance(detail, str):
        msg = detail
    elif isinstance(detail, dict):
        msg = detail.get("message") or str(detail)
    elif isinstance(detail, list):      # input validation errors
        msg = "; ".join(f"{d.get('loc', ['input'])[-1]}: {d.get('msg')}" for d in detail)
    else:
        msg = res.reason_phrase or "Request failed"
    return ApiError(res.status_code, msg, detail)


def logout(message: str | None = None) -> None:
    st.session_state.clear()
    if st.user.get("is_logged_in"):
        st.session_state["end_google"] = True      # the login page ends the Google session
    if message:
        st.session_state["login_message"] = message


def _send(method: str, path: str, json=None, params=None):
    client = backend()
    params = {k: v for k, v in (params or {}).items() if v not in (None, "", False)}

    def go():
        tokens = st.session_state.get("tokens")
        headers = {"Authorization": f"Bearer {tokens['access_token']}"} if tokens else {}
        if ip := st.context.ip_address:
            headers["X-Visitor-IP"] = str(ip)
        return client.request(method, "/api/v1" + path, json=json, params=params, headers=headers)

    res = go()
    tokens = st.session_state.get("tokens")
    if res.status_code == 401 and tokens and not path.startswith("/auth/login"):
        fresh = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        if fresh.status_code == 200:
            st.session_state["tokens"] = fresh.json()
            res = go()
        if res.status_code == 401:
            logout("Your session ended. Please sign in again.")
            st.rerun()
    if res.status_code >= 400:
        raise _error(res)
    return res


def _body(res):
    return None if res.status_code == 204 or not res.content else res.json()


def get(path, **params):
    return _body(_send("GET", path, params=params))


def post(path, json=None, **params):
    return _body(_send("POST", path, json=json, params=params))


def patch(path, json):
    return _body(_send("PATCH", path, json=json))


def put(path, json):
    return _body(_send("PUT", path, json=json))


def delete(path):
    _send("DELETE", path)


def download(path, **params) -> tuple[bytes, str, str]:
    res = _send("GET", path, params=params)
    name = re.search(r'filename="([^"]+)"', res.headers.get("content-disposition", ""))
    return res.content, name.group(1) if name else "download", res.headers.get("content-type", "application/octet-stream")


def login(email: str, password: str) -> None:
    st.session_state.pop("tokens", None)
    st.session_state["tokens"] = post("/auth/login", {"email": email, "password": password})
    st.session_state["user"] = get("/auth/me")
