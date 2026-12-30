"""Sign in and Create Account on one card, with a panel that slides between them."""
import base64
import hmac
import os
from pathlib import Path

import streamlit as st
from pydantic import ValidationError
from sqlalchemy import func, select

from app.core.rate_limit import check_rate_limit
from app.core.security import hash_password
from app.db.models import AuditLog, User
from app.db.session import SessionLocal
from app.schemas.schemas import UserCreate
from st_app import api, social_login, ui

LOGO = Path(__file__).resolve().parents[1] / "assets" / "logo.webp"
SENT = "Request received. You can sign in once an administrator approves it."

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap');
.stApp {background:#f7f8fc; font-family:Inter,Arial,sans-serif; color:#0e1116;}
.stApp h2, .stApp h3, .stApp p, .stApp input, .stApp button {font-family:Inter,Arial,sans-serif;}
header[data-testid="stHeader"] {background:transparent; height:75px;}
.block-container {padding:112px 1rem 2rem; max-width:928px;}
.topbar {position:fixed; inset:0 0 auto; height:75px; background:#fff; border-top:3px solid transparent;
  border-image:linear-gradient(90deg,#0c4ea2,#8fd6a8,#139954) 1; box-shadow:0 2px 14px #0e1b3312; z-index:99;}
.topbar img {height:49px; margin:11px 16px;}
.st-key-card {position:relative; background:#fff; border-radius:24px; box-shadow:0 18px 50px #0e1b3322;
  min-height:600px; justify-content:center;}
.st-key-signin, .st-key-signup {padding:28px 36px; justify-content:center; transition:visibility 0s .3s;}
.st-key-card [data-testid="stHorizontalBlock"] {gap:0;}
.st-key-card h2 {text-align:center; font-size:28px;}
.sub {text-align:center; color:#6b7078; font-size:14px; margin:0;}
.st-key-card [data-testid="stForm"] {border:0; padding:0;}
.st-key-card [data-baseweb="input"] {background:#fff; border:1px solid #e3e6ee; border-radius:12px;}
.st-key-card [data-baseweb="base-input"], .st-key-card input, .st-key-card [data-baseweb="input"] button {background:#fff !important; color:#0e1116 !important; caret-color:#0e1116;}
.st-key-card [data-testid="stTextInputRootElement"] {background:#fff; border-color:#e3e6ee;}
.st-key-card [data-testid="stTextInputRootElement"] * {background-color:#fff !important;}
.st-key-card input::placeholder {color:#6b7078 !important; -webkit-text-fill-color:#6b7078;}
.st-key-card [data-baseweb="input"] button svg {color:#0e1116;}
.st-key-card label, .st-key-card label p, .st-key-card h2, .st-key-card h3 {color:#0e1116;}
.st-key-card [data-baseweb="input"]:focus-within {border-color:#139954;}
.st-key-card .st-key-panel h3 {color:#fff;}
.st-key-card button, .st-key-card a[data-testid^="stBaseLinkButton"] {border-radius:999px; min-height:40px;
  border:1px solid #e3e6ee; background:#fff; color:#0e1116;}
.st-key-card [data-testid="stFormSubmitButton"] button {background:#139954; border-color:#139954; color:#fff;
  box-shadow:0 8px 18px #13995440;}
.st-key-panel {position:absolute; top:0; bottom:0; width:50%; z-index:5; border-radius:24px;
  justify-content:center; align-items:center; text-align:center; padding:32px;
  background:linear-gradient(155deg,#139954 0%,#0c4ea2 62%,#09264b 100%);
  transition:left .6s cubic-bezier(.65,0,.35,1);}
.st-key-panel h3, .st-key-panel p {color:#fff; text-align:center;}
.st-key-panel h3 {font-size:28px;}
.st-key-card .st-key-panel button {background:transparent; border-color:#fff; color:#fff; padding:0 38px;}
.st-key-card .st-key-panel button:hover {background:#fff; color:#0c4ea2;}
.st-key-card:has(.st-key-setup) {max-width:480px; margin:0 auto; min-height:0;}
.st-key-setup {padding:36px 40px 40px; gap:.75rem;}
@media (max-width:640px) {
  .st-key-setup {padding:28px 22px;}
  .block-container {padding-top:92px;}
  .st-key-panel {position:static; width:100%; min-height:0;}
  .st-key-%(hidden)s {display:none;}
  [data-testid="stColumn"]:has(.st-key-%(hidden)s) {display:none;}
}
@media (prefers-reduced-motion:reduce) {.st-key-panel {transition:none;}}
@media (min-width:641px) {
  .st-key-panel {left:%(left)s;}
  .st-key-%(hidden)s {visibility:hidden;}
}
"""


def _has_users() -> bool:
    with SessionLocal() as db:
        return bool(db.scalar(select(func.count()).select_from(User)))


def _create_user(email: str, name: str, password: str, role: str, active: bool) -> None:
    body = UserCreate(email=email, name=name, password=password, role=role)   # same rules as the API
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == body.email.lower())):
            return      # same reply as a new request, so the form does not reveal who has an account
        user = User(email=body.email.lower(), name=body.name, role=role, is_active=active,
                    password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
        db.add(AuditLog(user_id=user.id, action="user_created", detail={"email": user.email, "role": role}))
        db.commit()


def _invalid(exc: ValidationError) -> None:
    st.error(ui.md("; ".join(f"{e['loc'][-1]}: {e['msg']}" for e in exc.errors())))


def _setup() -> None:
    st.html('<h2>Create administrator</h2><p class="sub">Set up the first account for your team</p>')
    code = os.environ.get("SETUP_CODE", "")
    if not code:
        st.info("To protect a public app, first set `SETUP_CODE` in the app's secrets, restart, then come back.")
        return
    with st.form("setup"):
        given = st.text_input("Setup code", type="password", placeholder="Code from the app's secrets")
        name = st.text_input("Your name", placeholder="Name")
        email = st.text_input("Email", placeholder="Enter e-mail")
        password = st.text_input("Password", type="password", placeholder="At least 10 characters")
        if st.form_submit_button("Create administrator", type="primary", width="stretch"):
            if not hmac.compare_digest(given.encode(), code.encode()):
                st.error("That setup code is not correct.")
            elif _has_users():
                st.error("An account already exists. Sign in instead.")
            else:
                try:
                    _create_user(email.strip(), name.strip(), password, "admin", True)
                    api.login(email.strip(), password)
                except ValidationError as exc:
                    _invalid(exc)
                except api.ApiError as exc:
                    ui.fail(exc)
                else:
                    st.rerun()


def _sign_in_form() -> None:
    st.html('<h2>Sign In</h2><p class="sub">Sign in with your email and password</p>')
    if message := st.session_state.pop("login_message", None):
        st.warning(message)
    social_login.handle()
    with st.form("login"):
        email = st.text_input("Email", placeholder="Enter e-mail")
        password = st.text_input("Password", type="password", placeholder="Enter password")
        if st.form_submit_button("Sign in", width="stretch"):
            try:
                api.login(email.strip(), password)
            except api.ApiError as exc:
                ui.fail(exc)
            else:
                st.rerun()
    social_login.buttons("signin")


def _sign_up_form() -> None:
    st.html('<h2>Create Account</h2><p class="sub">An administrator approves new accounts</p>')
    with st.form("signup"):
        name = st.text_input("Full name", placeholder="Name")
        email = st.text_input("Work email", placeholder="Enter e-mail")
        password = st.text_input("New password", type="password", placeholder="At least 10 characters")
        if st.form_submit_button("Sign up", width="stretch"):
            try:
                check_rate_limit(f"signup:{st.context.ip_address}", limit=5, window_seconds=3600)
                _create_user(email.strip(), name.strip(), password, "employee", False)
            except ValidationError as exc:
                _invalid(exc)
            except Exception as exc:      # the rate limit raises an HTTPException
                st.error(ui.md(getattr(exc, "detail", "Could not send the request. Try again.")))
            else:
                st.success(SENT)
    social_login.buttons("signup")


def _switch() -> None:
    st.session_state["auth_mode"] = "signin" if st.session_state.get("auth_mode") == "signup" else "signup"


def render() -> None:
    signup = st.session_state.get("auth_mode") == "signup"
    css = CSS.replace("%(left)s", "0" if signup else "50%").replace("%(hidden)s", "signin" if signup else "signup")
    logo = base64.b64encode(LOGO.read_bytes()).decode()
    st.html(f"<style>{css}</style>")
    st.html(f'<div class="topbar"><img alt="Collab Softech" src="data:image/webp;base64,{logo}"></div>')
    with st.container(key="card"):
        if not _has_users():
            st.html("<style>.stApp {background:linear-gradient(135deg,#071222,#0c4ea2 55%,#139954) fixed;}</style>")
            with st.container(key="setup"):
                _setup()
            return
        left, right = st.columns(2)
        with left, st.container(key="signin"):
            _sign_in_form()
        with right, st.container(key="signup"):
            _sign_up_form()
        with st.container(key="panel"):
            if signup:
                st.html("<h3>Welcome to Collab Softech</h3>"
                        "<p>Already have an account? Sign in with your email and password.</p>")
            else:
                st.html("<h3>Hello!</h3><p>New here? Sign up to ask for access to SEO Smart Automation.</p>")
            st.button("Sign in" if signup else "Sign up", key="switch", on_click=_switch)
