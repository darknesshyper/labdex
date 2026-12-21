"""#63: read-only API tokens."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlmodel import select

from app import auth, tokens
from app.config import settings
from app.models import ApiToken

ENV_TOKEN = "made-up-token-for-the-tests-0123456789"


@pytest.fixture
def admin(client, tmp_path, monkeypatch):
    """A client that is logged in with the password."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "auth", "password")
    monkeypatch.setattr(settings, "password_hash", auth.hash_password("pw"))
    auth._failures.clear()
    assert client.post("/api/auth/login", json={"password": "pw"}).status_code == 200
    return client


@pytest.fixture
def script(admin):
    """A client without a session, as a script has it."""
    return TestClient(admin.app)


def create(admin, name="Home Assistant"):
    r = admin.post("/api/auth/tokens", json={"name": name})
    assert r.status_code == 201
    return r.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_token_reads(admin, script):
    made = create(admin)
    assert made["token"].startswith("labdex_")
    assert script.get("/api/entities").status_code == 401
    for path in ("/api/entities", "/api/changes", "/api/export.zip", "/api/openapi.json"):
        assert script.get(path, headers=bearer(made["token"])).status_code == 200, path
    lower = {"Authorization": f"bearer {made['token']}"}
    assert script.get("/api/entities", headers=lower).status_code == 200


@pytest.mark.parametrize("value", ["Bearer", "Bearer ", "Bearer labdex_wrong", "Basic YTpi"])
def test_wrong_tokens_are_refused(admin, script, value):
    create(admin)
    assert script.get("/api/entities", headers={"Authorization": value}).status_code == 401


def test_the_stored_hash_is_not_a_token(admin, script, session):
    create(admin)
    stored = session.exec(select(ApiToken)).one().token_hash
    assert script.get("/api/entities", headers=bearer(stored)).status_code == 401


def test_token_cannot_write(admin, script):
    """Not even with the CSRF header the UI sends."""
    headers = {**bearer(create(admin)["token"]), "X-Labdex-CSRF": "1"}
    for method, path in [
        ("POST", "/api/scans"),
        ("PUT", "/api/schedule"),
        ("POST", "/api/notifications/test"),
        ("POST", "/api/auth/tokens"),
        ("DELETE", "/api/auth/tokens/1"),
    ]:
        assert script.request(method, path, headers=headers).status_code == 403, path
    assert len(admin.get("/api/auth/tokens").json()["tokens"]) == 1


@pytest.mark.parametrize(
    "path", ["/api/config", "/api/config/", "/api/%63onfig", "/api/config/ssh-key"]
)
def test_token_cannot_read_the_config(admin, script, path):
    r = script.get(path, headers=bearer(create(admin)["token"]))
    assert r.status_code == 403


def test_token_cannot_list_tokens(admin, script):
    headers = bearer(create(admin)["token"])
    assert script.get("/api/auth/tokens", headers=headers).status_code == 403
    assert script.get("/api/auth/me", headers=headers).json()["user"] is None


def test_token_is_shown_once_and_stored_hashed(admin, session):
    made = create(admin, "  backup script ")
    listed = admin.get("/api/auth/tokens")
    assert made["token"] not in listed.text
    assert listed.json() == {
        "env": False,
        "tokens": [
            {
                "id": made["id"],
                "name": "backup script",
                "created_at": made["created_at"],
                "last_used_at": None,
            }
        ],
    }
    assert made["created_at"].endswith("+00:00")
    row = session.exec(select(ApiToken)).one()
    assert made["token"] not in str(row.model_dump())


def test_last_use_is_stored_at_most_once_a_minute(admin, script, monkeypatch):
    headers = bearer(create(admin)["token"])

    def last_used():
        return admin.get("/api/auth/tokens").json()["tokens"][0]["last_used_at"]

    script.get("/api/entities", headers=headers)
    first = last_used()
    assert first
    script.get("/api/entities", headers=headers)
    assert last_used() == first
    later = tokens.now() + timedelta(minutes=2)
    monkeypatch.setattr(tokens, "now", lambda: later)
    script.get("/api/entities", headers=headers)
    assert last_used() > first


def test_a_locked_database_does_not_fail_the_request(admin, script, monkeypatch):
    headers = bearer(create(admin)["token"])

    def locked(*_):
        raise OperationalError("UPDATE", {}, Exception("database is locked"))

    monkeypatch.setattr(tokens, "update", locked)
    assert script.get("/api/entities", headers=headers).status_code == 200


def test_revoked_token_stops_working(admin, script):
    keep, gone = create(admin, "a"), create(admin, "b")
    assert admin.delete(f"/api/auth/tokens/{gone['id']}").status_code == 200
    assert script.get("/api/entities", headers=bearer(gone["token"])).status_code == 401
    assert script.get("/api/entities", headers=bearer(keep["token"])).status_code == 200
    assert admin.delete(f"/api/auth/tokens/{gone['id']}").status_code == 404


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_name_is_checked(admin, name):
    assert admin.post("/api/auth/tokens", json={"name": name}).status_code == 422


def test_managing_tokens_needs_the_session(admin, script):
    csrf = {"X-Labdex-CSRF": "1"}
    assert script.get("/api/auth/tokens").status_code == 401
    assert script.post("/api/auth/tokens", json={"name": "x"}, headers=csrf).status_code == 401
    no_csrf = {"X-Labdex-CSRF": ""}
    assert admin.post("/api/auth/tokens", json={"name": "x"}, headers=no_csrf).status_code == 403


def test_without_a_login_there_are_no_tokens(client):
    assert client.get("/api/auth/tokens").status_code == 403
    assert client.post("/api/auth/tokens", json={"name": "x"}).status_code == 403


def test_proxy_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "auth", "proxy")
    made = client.post(
        "/api/auth/tokens", json={"name": "x"}, headers={"Remote-User": "alice"}
    ).json()
    # A script reaches Labdex directly, so its address is not the proxy's.
    monkeypatch.setattr(settings, "auth_trusted_proxies", "10.0.0.0/8")
    assert client.get("/api/entities", headers=bearer(made["token"])).status_code == 200
    assert client.post("/api/scans", headers=bearer(made["token"])).status_code == 403


def test_token_from_the_environment(admin, script, monkeypatch):
    assert script.get("/api/entities", headers=bearer(ENV_TOKEN)).status_code == 401
    monkeypatch.setattr(settings, "api_token", ENV_TOKEN)
    assert script.get("/api/entities", headers=bearer(ENV_TOKEN)).status_code == 200
    assert script.get("/api/config", headers=bearer(ENV_TOKEN)).status_code == 403
    listed = admin.get("/api/auth/tokens")
    assert listed.json() == {"env": True, "tokens": []}
    assert ENV_TOKEN not in listed.text


def test_short_token_from_the_environment_stops_the_start(engine, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "api_token", "short")
    with pytest.raises(RuntimeError, match="LABDEX_API_TOKEN"), TestClient(app):
        pass
