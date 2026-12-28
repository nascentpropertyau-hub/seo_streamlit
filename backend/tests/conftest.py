import os

# The tests TRUNCATE tables, so they only ever run against a database whose name contains "test".
TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://postgres@/seo_test?host=/tmp&port=5433")
from sqlalchemy.engine import make_url  # noqa: E402
assert "test" in (make_url(TEST_DB).database or ""), "Refusing to run tests on a non-test database"
os.environ["DATABASE_URL"] = TEST_DB
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest-only-0123456789"
os.environ["CELERY_EAGER"] = "true"
os.environ["PAGESPEED_API_KEY"] = ""

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.rate_limit import reset_rate_limits  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.models import Client, ClientAssignment, User  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402


SQLITE = TEST_DB.startswith("sqlite")


def _build_schema():
    """Build the schema through the real migrations (so triggers are tested too)."""
    if SQLITE:
        engine.dispose()
        path = make_url(TEST_DB).database
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
    else:
        with engine.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session", autouse=True)
def migrated():
    _build_schema()
    yield


@pytest.fixture(autouse=True)
def clean():
    reset_rate_limits()
    if SQLITE:
        _build_schema()  # DELETE would trip the append-only triggers; a fresh file is cheap
    else:
        with engine.begin() as c:  # TRUNCATE does not fire the append-only triggers
            names = ", ".join(t.name for t in Base.metadata.sorted_tables)
            c.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def db():
    with SessionLocal() as s:
        yield s


def make_user(db, email, role="employee", name=None):
    u = User(email=email, name=name or email.split("@")[0].title(), role=role,
             password_hash=hash_password("correct-horse-battery"))
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def admin(db):
    return make_user(db, "admin@x.com", "admin", "Alice Admin")


@pytest.fixture
def manager(db):
    return make_user(db, "manager@x.com", "manager", "Mona Manager")


@pytest.fixture
def emp1(db):
    return make_user(db, "e1@x.com", "employee", "Ravi")


@pytest.fixture
def emp2(db):
    return make_user(db, "e2@x.com", "employee", "Sana")


@pytest.fixture
def client_a(db, emp1):
    c = Client(name="Client A")
    db.add(c)
    db.commit()
    db.add(ClientAssignment(user_id=emp1.id, client_id=c.id))
    db.commit()
    return c


@pytest.fixture
def client_b(db, emp2):
    c = Client(name="Client B")
    db.add(c)
    db.commit()
    db.add(ClientAssignment(user_id=emp2.id, client_id=c.id))
    db.commit()
    return c
