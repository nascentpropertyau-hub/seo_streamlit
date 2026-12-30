"""Drives the real Streamlit pages against a fresh SQLite database.  Run: pytest streamlit_tests
The tests build on each other and run in file order."""
from streamlit.testing.v1 import AppTest

from conftest import ROOT

APP = str(ROOT / "streamlit_app.py")
PASSWORD = "correct-horse-battery"


def fresh():
    return AppTest.from_file(APP, default_timeout=60)


def by_label(widgets, text):
    return next(w for w in widgets if w.label.startswith(text))


def ok(at):
    assert not at.exception, [e.value for e in at.exception]
    return at


def reset_limits():
    from app.core.rate_limit import reset_rate_limits
    reset_rate_limits()


def sign_in(email):
    fresh().run()      # makes sure the backend is loaded
    reset_limits()
    at = ok(fresh().run())
    by_label(at.text_input, "Email").input(email)
    by_label(at.text_input, "Password").input(PASSWORD)
    by_label(at.button, "Sign in").click()
    return ok(at.run())


def _page(name):
    import importlib

    import streamlit as st

    from st_app import ui
    ui.show_flash()
    st.session_state.setdefault("visited", name)
    importlib.import_module(f"st_app.views.{name}").render()


def page(name, email="admin@x.com", client=None):
    """One page on its own, signed in through the real login endpoint."""
    session = sign_in(email).session_state
    at = AppTest.from_function(_page, args=(name,), default_timeout=60)
    at.session_state["tokens"] = session["tokens"]
    at.session_state["user"] = session["user"]
    if client:
        at.session_state["client"] = client
    return ok(at.run())


def api_as(email):
    from st_app.bootstrap import backend
    client = backend()
    reset_limits()
    token = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
    return lambda method, path, **kw: client.request(method, "/api/v1" + path, headers={"Authorization": f"Bearer {token}"}, **kw)


def errors(at):
    return [e.value for e in at.error]


def test_first_admin_needs_setup_code():
    at = ok(fresh().run())
    for label, value in [("Setup code", "wrong"), ("Your name", "Alice"), ("Email", "admin@x.com"), ("Password", PASSWORD)]:
        by_label(at.text_input, label).input(value)
    by_label(at.button, "Create administrator").click()
    at.run()
    assert "not correct" in errors(at)[0]
    by_label(at.text_input, "Setup code").input("open-sesame")
    by_label(at.button, "Create administrator").click()
    ok(at.run())
    assert at.session_state["user"]["role"] == "admin"
    assert at.title[0].value == "Home"


def test_wrong_password_is_refused():
    at = ok(fresh().run())
    by_label(at.text_input, "Email").input("admin@x.com")
    by_label(at.text_input, "Password").input("nope")
    by_label(at.button, "Sign in").click()
    at.run()
    assert "Incorrect email or password" in errors(at)[0].replace("\\", "")


def test_admin_creates_users_clients_and_access():
    at = page("admin")
    for email, name, role in [("e1@x.com", "Ravi", "employee"), ("m@x.com", "Mona", "manager")]:
        by_label(at.text_input, "Name").input(name)
        by_label(at.text_input, "Email").input(email)
        by_label(at.text_input, "Temporary password").input(PASSWORD)
        by_label(at.selectbox, "Role").set_value(role)
        by_label(at.button, "Create user").click()
        ok(at.run())
        assert not errors(at)
    api = api_as("admin@x.com")
    a = api("POST", "/clients", json={"name": "Client A"}).json()
    api("POST", "/clients", json={"name": "Client B"})
    at = page("admin")
    by_label(at.selectbox, "Client").set_value(a["id"])
    by_label(at.selectbox, "Employee").set_value(next(u["id"] for u in api("GET", "/users").json() if u["email"] == "e1@x.com"))
    by_label(at.button, "Assign").click()
    ok(at.run())
    assert [c["name"] for c in api_as("e1@x.com")("GET", "/clients").json()] == ["Client A"]


def test_every_page_renders_for_every_role():
    pages = ["dashboard", "audit", "backlinks", "discovery", "keywords", "technical", "tasks", "reports", "notifications"]
    for email in ("admin@x.com", "m@x.com", "e1@x.com"):
        for name in pages:
            at = page(name, email)
            assert not errors(at), (email, name, errors(at))
    assert "permission" in errors(page("admin", "e1@x.com"))[0]


def log_backlink(at, client_id, reason=None):
    at.session_state["client"] = client_id
    at.run()
    by_label(at.text_input, "Directory").input("https://directory-one.com")
    by_label(at.text_input, "Client page").input("https://client-a.com/services")
    if reason:
        by_label(at.text_input, "OVERRIDE").input(reason)
    by_label(at.button, "Save").click()
    return ok(at.run())


def test_duplicate_rule_and_admin_override():
    api = api_as("admin@x.com")
    client = next(c for c in api("GET", "/clients").json() if c["name"] == "Client A")
    total = lambda: len(api("GET", "/backlinks").json()["items"])  # noqa: E731
    log_backlink(page("backlinks", "e1@x.com"), client["id"])
    assert total() == 1
    again = log_backlink(page("backlinks", "e1@x.com"), client["id"])
    assert any("Duplicate blocked" in w.value for w in again.warning)
    assert not [w for w in again.text_input if w.label.startswith("OVERRIDE")], "employees cannot override"
    assert total() == 1
    at = log_backlink(page("backlinks"), client["id"])
    log_backlink(at, client["id"], reason="Client asked for a second listing page")
    assert total() == 2, errors(at)


def test_csv_import_excludes_duplicates():
    at = page("discovery")
    by_label(at.text_area, "Or paste").input("url,category\ndirectory-one.com,business_directory\nnew-site.org,blog\n")
    ok(at.run())
    by_label(at.button, "Check and import").click()
    ok(at.run())
    values = {m.label: m.value for m in at.metric}
    assert (values["New sites saved"], values["Duplicates excluded"]) == ("1", "1")


def test_task_flow():
    at = page("tasks", "e1@x.com")
    by_label(at.text_input, "What needs").input("Write meta descriptions")
    by_label(at.button, "Create task").click()
    ok(at.run())
    assert not errors(at), errors(at)
    api = api_as("e1@x.com")
    task = api("GET", "/tasks").json()["items"][0]
    by_label(at.selectbox, "Open a task").set_value(task["id"])
    ok(at.run())
    by_label(at.button, "Start").click()
    ok(at.run())
    by_label(at.text_input, "Add a comment").input("Half done")
    by_label(at.button, "Post").click()
    ok(at.run())
    by_label(at.button, "Mark complete").click()
    ok(at.run())
    detail = api("GET", f"/tasks/{task['id']}").json()
    assert detail["status"] == "completed"
    assert {"created", "status", "comment"} <= {e["event"] for e in detail["events"]}
    assert not errors(at)


def test_keywords_show_cost_but_do_not_spend():
    api = api_as("admin@x.com")
    client = next(c for c in api("GET", "/clients").json() if c["name"] == "Client A")
    at = page("keywords", client=client["id"])
    by_label(at.text_area, "Keywords").input("emergency plumber\nboiler repair")
    by_label(at.text_input, "Domain to track").input("client-a.com")
    by_label(at.button, "Add keywords").click()
    ok(at.run())
    assert len(api("GET", f"/clients/{client['id']}/keywords").json()["items"]) == 2, errors(at)
    by_label(at.button, "Check rankings").click()
    ok(at.run())
    assert by_label(at.button, "Confirm and check").disabled      # DataForSEO is not connected
    by_label(at.selectbox, "Keyword").set_value(api("GET", f"/clients/{client['id']}/keywords").json()["items"][0]["id"])
    ok(at.run())
    assert not errors(at)


def test_report_generate_and_export():
    at = page("reports", client=api_as("admin@x.com")("GET", "/clients").json()[0]["id"])
    by_label(at.button, "Generate report").click()
    ok(at.run())
    assert not errors(at), errors(at)
    for fmt, magic in [("pdf", b"%PDF"), ("xlsx", b"PK"), ("csv", b"PK")]:
        by_label(at.selectbox, "Export as").set_value(fmt)
        ok(at.run())
        by_label(at.button, "Prepare download").click()
        ok(at.run())
        assert at.session_state["rep_file"][2][0].startswith(magic), errors(at)


def test_technical_scan_and_audit_refuse_private_addresses():
    api = api_as("admin@x.com")
    client = api("GET", "/clients").json()[0]
    at = page("audit", client=client["id"])
    by_label(at.text_input, "URL").input("http://127.0.0.1/admin")
    by_label(at.button, "Run audit").click()
    ok(at.run())
    assert "Invalid website URL" in errors(at)[0]


def test_disabled_account_is_signed_out():
    api = api_as("admin@x.com")
    uid = next(u["id"] for u in api("GET", "/users").json() if u["email"] == "e1@x.com")
    at = sign_in("e1@x.com")
    api("PATCH", f"/users/{uid}", json={"is_active": False})
    ok(at.run())
    assert "user" not in at.session_state
    api("PATCH", f"/users/{uid}", json={"is_active": True})


def test_login_limit_is_per_visitor():
    from st_app.bootstrap import backend
    client = backend()
    reset_limits()
    attempt = lambda ip: client.post("/api/v1/auth/login", json={"email": "admin@x.com", "password": "bad"},  # noqa: E731
                                     headers={"X-Visitor-IP": ip}).status_code
    assert [attempt("10.0.0.1") for _ in range(11)][-1] == 429
    assert attempt("10.0.0.2") == 401


def test_new_menu_and_one_client_selector():
    at = sign_in("admin@x.com")
    assert [b.label for b in at.sidebar.selectbox] == ["Client"]
    assert at.title[0].value == "Home"
    client = api_as("admin@x.com")("GET", "/clients").json()[0]["id"]
    at.sidebar.selectbox[0].set_value(client)
    ok(at.run())
    assert at.session_state["client"] == client


def test_grouped_menu_pages_draw():
    for name in ("audit_page", "rankings_page", "backlinks_page"):
        session = sign_in("admin@x.com").session_state

        def draw(screen):
            from st_app.views import groups
            getattr(groups, screen)()

        at = AppTest.from_function(draw, args=(name,), default_timeout=60)
        at.session_state["tokens"], at.session_state["user"] = session["tokens"], session["user"]
        ok(at.run())
        assert not errors(at), (name, errors(at))


def test_assistant_asks_and_shares_results_only_when_ticked(monkeypatch):
    from st_app import assistant
    seen = []
    monkeypatch.setattr(assistant, "ready", lambda: True)
    monkeypatch.setattr(assistant, "ask", lambda history, data="": seen.append((history, data)) or "Fix the title.")
    reset_limits()
    at = sign_in("admin@x.com")
    next(b for b in at.button if b.label == "Assistant").click()
    ok(at.run())
    at.chat_input[0].set_value("What is a canonical tag?")
    ok(at.run())
    assert seen[-1][1] == "", "results must not be sent unless the box is ticked"
    by_label(at.checkbox, "Let the assistant").check()
    ok(at.run())
    at.chat_input[0].set_value("What should I fix first?")
    ok(at.run())
    history, data = seen[-1]
    assert "totals" in data and "@" not in data and history[-1]["text"] == "What should I fix first?"
    assert [m["role"] for m in at.session_state["chat"]] == ["user", "assistant"] * 2


def test_assistant_request_and_errors(monkeypatch):
    import httpx
    import pytest

    from st_app import assistant
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    calls = []

    def reply(url, **kw):
        calls.append(url)
        if "flash-lite" not in url:
            return httpx.Response(429)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "hidden", "thought": True}, {"text": "Hello"}]}}]})

    monkeypatch.setattr(assistant.httpx, "post", reply)
    assert assistant.ask([{"role": "user", "text": "hi"}]) == "Hello" and len(calls) == 2
    monkeypatch.setattr(assistant.httpx, "post", lambda url, **kw: httpx.Response(403))
    with pytest.raises(assistant.AssistantError, match="GEMINI_API_KEY"):
        assistant.ask([{"role": "user", "text": "hi"}])
    assert assistant.safe("![x](http://evil) <b>") == r"\!\[x\](http://evil) \<b\>"
