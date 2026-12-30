"""Google and Facebook sign-in / sign-up.

Google uses Streamlit's built-in OIDC login. Facebook has no compatible OIDC flow,
so it uses the OAuth code flow here. New people get a disabled "employee" account
that an administrator has to enable."""
import hashlib
import hmac
import os
import secrets
import time
from urllib.parse import urlencode

import httpx
import streamlit as st
from sqlalchemy import func, select
from streamlit.web.server.starlette.starlette_app_utils import decode_xsrf_token_string

from app.core.security import create_token, hash_password
from app.db.models import AuditLog, User
from app.db.session import SessionLocal

FB_DIALOG = "https://www.facebook.com/v23.0/dialog/oauth"
FB_GRAPH = "https://graph.facebook.com/v23.0"
PENDING = "Your account is waiting for an administrator to approve it."


def _google_ready() -> bool:
    try:
        return "google" in st.secrets.get("auth", {})
    except FileNotFoundError:
        return False


def _facebook_config():
    values = [os.environ.get(k, "") for k in ("FACEBOOK_APP_ID", "FACEBOOK_APP_SECRET", "FACEBOOK_REDIRECT_URI")]
    return values if all(values) else None


def _browser_key() -> bytes | None:
    """A value only this browser holds, so a callback link cannot be replayed in someone else's."""
    cookie = st.context.cookies.get("_streamlit_xsrf")
    return decode_xsrf_token_string(cookie)[0] if cookie else None


def _sign_state(stamp: str, secret: str, browser: bytes) -> str:
    return hmac.new(secret.encode(), stamp.encode() + browser, hashlib.sha256).hexdigest()


def _new_state(secret: str, browser: bytes) -> str:
    stamp = str(int(time.time()))
    return f"{stamp}.{_sign_state(stamp, secret, browser)}"


def _valid_state(state: str, secret: str, browser: bytes | None) -> bool:
    stamp, _, signature = state.partition(".")
    if not browser or not stamp.isdigit() or time.time() - int(stamp) > 600:
        return False
    return hmac.compare_digest(signature.encode(), _sign_state(stamp, secret, browser).encode())


def _sign_in(email: str, name: str, provider: str) -> str | None:
    """Sign in by verified email, or create a pending account. Returns an error message."""
    email = email.strip().lower()
    with SessionLocal() as db:
        if not db.scalar(select(func.count()).select_from(User)):
            return "Create the first administrator before using social sign-in."
        user = db.scalar(select(User).where(User.email == email))
        if not user:
            user = User(email=email, name=(name or email)[:120], role="employee", is_active=False,
                        password_hash=hash_password(secrets.token_urlsafe(32)))
            db.add(user)
            db.flush()
            db.add(AuditLog(user_id=user.id, action="user_created", detail={"email": email, "via": provider}))
            db.commit()
            return PENDING
        if not user.is_active:
            return PENDING
        if provider == "facebook" and user.role != "employee":
            return "Administrators and managers must sign in with Google or a password."
        db.add(AuditLog(user_id=user.id, action="login", detail={"via": provider}))
        db.commit()
        st.session_state["tokens"] = {"access_token": create_token(user.id, "access"),
                                      "refresh_token": create_token(user.id, "refresh"),
                                      "token_type": "bearer"}
    st.session_state["user"] = {}      # streamlit_app.py reloads it from /auth/me
    return None


def _facebook_profile(code: str) -> dict:
    app_id, secret, redirect = _facebook_config()
    res = httpx.post(f"{FB_GRAPH}/oauth/access_token", timeout=15,
                     data={"client_id": app_id, "client_secret": secret, "redirect_uri": redirect, "code": code})
    res.raise_for_status()
    token = res.json()["access_token"]
    proof = hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()
    res = httpx.get(f"{FB_GRAPH}/me", timeout=15, params={"fields": "name,email", "appsecret_proof": proof},
                    headers={"Authorization": f"Bearer {token}"})
    res.raise_for_status()
    return res.json()


def handle() -> None:
    """Call at the top of the login page: finishes a Google or Facebook sign-in."""
    if st.session_state.pop("end_google", False):
        st.logout()
        return
    error = None
    config = _facebook_config()
    if config and "state" in st.query_params and ("code" in st.query_params or "error" in st.query_params):
        code, state = st.query_params.get("code"), st.query_params["state"]
        st.query_params.clear()
        if not code:
            error = "Facebook sign-in was cancelled."
        elif not _valid_state(state, config[1], _browser_key()):
            error = "That sign-in link expired. Please try again."
        else:
            try:
                profile = _facebook_profile(code)
            except (httpx.HTTPError, KeyError, ValueError):
                error = "Facebook sign-in failed. Please try again."
            else:
                if not profile.get("email"):
                    error = "Facebook did not share an email address. Use Google or a password."
                else:
                    error = _sign_in(profile["email"], profile.get("name", ""), "facebook")
                    if not error:
                        st.rerun()
    elif st.user.get("is_logged_in"):
        if st.user.get("email_verified") not in (True, "true"):
            error = "Google has not verified this email address."
        else:
            error = _sign_in(st.user.get("email", ""), st.user.get("name", ""), "google")
            if not error:
                st.rerun()
        st.warning(error)
        st.button("Use a different account", on_click=st.logout)
        return
    if error:
        st.warning(error)


def buttons(page: str = "signin") -> None:
    """Draw the buttons under the form. `page` keeps the widget keys unique."""
    verb = "Sign up" if page == "signup" else "Sign in"
    if _google_ready():
        st.button(f"{verb} with Google", key=f"google_{page}", width="stretch",
                  on_click=st.login, args=("google",))
    config = _facebook_config()
    browser = _browser_key()
    if config and browser:
        query = urlencode({"client_id": config[0], "redirect_uri": config[2], "scope": "email,public_profile",
                           "state": _new_state(config[1], browser), "response_type": "code"})
        st.link_button(f"{verb} with Facebook", f"{FB_DIALOG}?{query}", width="stretch")
