"""Sign-in, and creation of the first administrator on an empty database."""
import hmac
import os

import streamlit as st
from pydantic import ValidationError

from st_app import api, ui


def _has_users() -> bool:
    from sqlalchemy import func, select

    from app.db.models import User
    from app.db.session import SessionLocal
    with SessionLocal() as db:
        return bool(db.scalar(select(func.count()).select_from(User)))


def _create_first_admin(email: str, name: str, password: str) -> None:
    from app.core.security import hash_password
    from app.db.models import AuditLog, User
    from app.db.session import SessionLocal
    from app.schemas.schemas import UserCreate

    body = UserCreate(email=email, name=name, password=password, role="admin")   # same rules as the API
    if _has_users():
        raise ValueError("An account already exists. Sign in instead.")
    with SessionLocal() as db:
        user = User(email=body.email.lower(), name=body.name, role="admin", password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
        db.add(AuditLog(user_id=user.id, action="user_created", detail={"email": user.email, "role": "admin"}))
        db.commit()


def _setup() -> None:
    st.subheader("Create the first administrator")
    code = os.environ.get("SETUP_CODE", "")
    if not code:
        st.info("To protect a public app, first set `SETUP_CODE` (any long phrase) in the app's secrets "
                "or environment, restart, then come back here.")
        return
    with st.form("setup"):
        given = st.text_input("Setup code", type="password")
        name = st.text_input("Your name")
        email = st.text_input("Email")
        password = st.text_input("Password (at least 10 characters)", type="password")
        if st.form_submit_button("Create administrator", type="primary"):
            if not hmac.compare_digest(given.encode(), code.encode()):
                st.error("That setup code is not correct.")
                return
            try:
                _create_first_admin(email.strip(), name.strip(), password)
                api.login(email.strip(), password)
            except ValidationError as exc:
                st.error(ui.md("; ".join(f"{e['loc'][-1]}: {e['msg']}" for e in exc.errors())))
                return
            except (ValueError, api.ApiError) as exc:
                st.error(ui.md(exc))
                return
            st.rerun()


def render() -> None:
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        st.title("SEO Smart Automation")
        if message := st.session_state.pop("login_message", None):
            st.warning(message)
        if not _has_users():
            _setup()
            return
        with st.form("login"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in", type="primary", width="stretch"):
                try:
                    api.login(email.strip(), password)
                except api.ApiError as exc:
                    ui.fail(exc)
                    return
                st.rerun()
