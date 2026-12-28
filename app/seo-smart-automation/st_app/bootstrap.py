"""Start-up: settings from Streamlit secrets, database migrations, and the in-process backend.

Import order matters: the environment must be set BEFORE anything from `app` is imported,
because the backend reads its settings once."""
import os
import secrets
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def _load_environment() -> None:
    try:
        items = dict(st.secrets)
    except FileNotFoundError:      # no secrets file: local run with defaults
        items = {}
    for key, value in items.items():
        if isinstance(value, (str, int, float, bool)):
            os.environ.setdefault(key.upper(), str(value))

    url = os.environ.get("DATABASE_URL") or f"sqlite:///{ROOT / 'seo_app.db'}"
    for prefix in ("postgres://", "postgresql://"):     # hosted databases often give these forms
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    os.environ["DATABASE_URL"] = url
    # No Redis or worker on Streamlit hosting: audits run inside the app.
    os.environ["CELERY_EAGER"] = "true"
    # Tokens never leave the server, so a per-process key is safe when none is configured.
    if not os.environ.get("SECRET_KEY"):
        os.environ["SECRET_KEY"] = secrets.token_urlsafe(48)
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))


def _with_visitor_ip(app):
    """Give the API the visitor's address, as a web server would, so the login rate limit stays
    per visitor. Only this process can reach the API, so the header cannot be forged from outside."""
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            ip = dict(scope["headers"]).get(b"x-visitor-ip")
            if ip:
                scope = {**scope, "client": (ip.decode("latin-1"), 0)}
        await app(scope, receive, send)
    return wrapped


@st.cache_resource(show_spinner="Starting the application...")
def backend():
    """Runs once per server process: migrate the database, then start the API and its schedulers."""
    _load_environment()
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "head")

    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(_with_visitor_ip(app), raise_server_exceptions=False)
    client.__enter__()      # keeps one event loop and runs the start-up hooks (schedulers)
    return client


def database_is_temporary() -> bool:
    return os.environ.get("DATABASE_URL", "").startswith("sqlite")
