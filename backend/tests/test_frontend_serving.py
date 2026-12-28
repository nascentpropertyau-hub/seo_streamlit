from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import mount_frontend


def test_serves_built_app_and_blocks_traversal(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>APP</html>")
    (dist / "assets" / "a.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    app = FastAPI()

    @app.get("/api/v1/ping")
    def ping():
        return {"ok": True}

    mount_frontend(app, dist)
    c = TestClient(app)
    assert c.get("/").text == "<html>APP</html>"
    assert c.get("/audit").text == "<html>APP</html>"                  # client-side route
    assert c.get("/assets/a.js").text == "console.log(1)"
    assert c.get("/api/v1/ping").json() == {"ok": True}
    assert c.get("/api/v1/nothing").status_code == 404                  # API 404s are not swallowed by the app
    for evil in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/../../secret.txt"):
        assert "TOP SECRET" not in c.get(evil).text, evil


def test_no_dist_means_no_catch_all(tmp_path):
    app = FastAPI()
    mount_frontend(app, tmp_path / "missing")
    assert TestClient(app).get("/").status_code == 404
