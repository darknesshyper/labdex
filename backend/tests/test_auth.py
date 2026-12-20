import pytest

from app import auth
from app.config import settings

CSRF = {"X-Labdex-CSRF": "1"}
NO_CSRF = {"X-Labdex-CSRF": ""}


def test_hash_and_verify():
    stored = auth.hash_password("s3cret")
    assert stored.startswith("scrypt$")
    assert auth.verify_password("s3cret", stored)
    assert not auth.verify_password("wrong", stored)
    assert not auth.verify_password("s3cret", "garbage")


def test_session_token_is_signed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    token = auth.make_session()
    assert auth.read_session(token) == "admin"
    raw, sig = token.rsplit(".", 1)
    assert auth.read_session(f"{raw}.{'A' * len(sig)}") is None
    assert auth.read_session("nonsense") is None


@pytest.fixture
def password_client(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "auth", "password")
    monkeypatch.setattr(settings, "password_hash", auth.hash_password("pw"))
    auth._failures.clear()
    return client


def test_password_mode(password_client):
    c = password_client
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/auth/me").json() == {"mode": "password", "user": None}
    assert c.get("/api/entities").status_code == 401

    assert (
        c.post("/api/auth/login", json={"password": "pw"}, headers=NO_CSRF).status_code == 403
    )  # no CSRF header
    assert c.post("/api/auth/login", json={"password": "no"}, headers=CSRF).status_code == 401
    r = c.post("/api/auth/login", json={"password": "pw"}, headers=CSRF)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie

    assert c.get("/api/entities").status_code == 200
    assert c.post("/api/scans", headers=NO_CSRF).status_code == 403  # writes need the CSRF header
    assert c.post("/api/scans", headers=CSRF).status_code == 200

    assert (
        c.post("/api/auth/logout", headers=NO_CSRF).status_code == 403
    )  # logout needs the CSRF header too
    assert c.get("/api/entities").status_code == 200
    c.post("/api/auth/logout", headers=CSRF)
    r = c.get("/api/entities")
    assert r.status_code == 401
    assert r.json()["mode"] == "password"


def test_login_is_rate_limited(password_client):
    for _ in range(auth.MAX_FAILURES):
        password_client.post("/api/auth/login", json={"password": "x"}, headers=CSRF)
    r = password_client.post("/api/auth/login", json={"password": "pw"}, headers=CSRF)
    assert r.status_code == 429


def test_proxy_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "auth", "proxy")
    assert client.get("/api/entities").status_code == 401
    ok = client.get("/api/entities", headers={"Remote-User": "david"})
    assert ok.status_code == 200
    me = client.get("/api/auth/me", headers={"Remote-User": "david"}).json()
    assert me == {"mode": "proxy", "user": "david"}

    monkeypatch.setattr(settings, "auth_trusted_proxies", "10.0.0.0/8")
    # The test client connects from "testclient", which is not in 10.0.0.0/8.
    assert client.get("/api/entities", headers={"Remote-User": "david"}).status_code == 401


def test_invalid_trusted_proxies_fail_closed(client, monkeypatch):
    monkeypatch.setattr(settings, "auth", "proxy")
    monkeypatch.setattr(settings, "auth_trusted_proxies", "not-a-network")
    assert client.get("/api/entities", headers={"Remote-User": "david"}).status_code == 401
    nets = auth.trusted_networks("10.0.0.0/8, bogus, ::1")
    assert [str(n) for n in nets] == ["10.0.0.0/8", "::1/128"]


def test_session_key_is_private_and_stable(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    key = auth._secret()
    path = tmp_path / "session.key"
    assert len(key) == 32
    assert path.stat().st_mode & 0o777 == 0o600
    assert auth._secret() == key


def test_password_mode_needs_a_password(engine, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(settings, "auth", "password")
    monkeypatch.setattr(settings, "password_hash", None)
    monkeypatch.setattr(settings, "password", None)
    with pytest.raises(RuntimeError), TestClient(app):
        pass


# --- Request hardening (security review, S3, S8, S11, S12) ----------------------------------


@pytest.mark.parametrize("mode", ["none", "proxy"])
def test_writes_need_the_csrf_header_in_every_mode(client, monkeypatch, mode):
    monkeypatch.setattr(settings, "auth", mode)
    monkeypatch.setattr(settings, "auth_trusted_proxies", "")
    headers = {**NO_CSRF, "Remote-User": "alice"}
    assert client.post("/api/scans", headers=headers).status_code == 403
    assert client.post("/api/sources/x/test", headers=headers).status_code == 403
    assert client.get("/api/entities", headers=headers).status_code == 200


def test_allowed_hosts(client, monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", "labdex.home.lan, *.example.org")
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    for host in ("labdex.home.lan", "labdex.home.lan:8000", "a.example.org", "localhost:8000"):
        assert client.get("/api/health", headers={"Host": host}).status_code == 200, host
    assert client.get("/api/health", headers={"Host": "example.org"}).status_code == 400
    assert client.get("/api/health", headers={"Host": "[::1]:8000"}).status_code == 200


def test_any_host_when_not_configured(client):
    assert client.get("/api/health", headers={"Host": "anything.lan"}).status_code == 200


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "same-origin"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]


def test_api_docs_are_behind_the_login(password_client):
    for path in ("/api/docs", "/api/openapi.json"):
        assert password_client.get(path).status_code == 401
    assert password_client.get("/openapi.json").status_code in (404, 200)  # UI fallback, no API
    assert "openapi" not in password_client.get("/openapi.json").text[:200].lower()


def test_proxy_mode_without_trusted_proxies_warns(monkeypatch, caplog):
    monkeypatch.setattr(settings, "auth", "proxy")
    monkeypatch.setattr(settings, "auth_trusted_proxies", "")
    auth.startup_warnings()
    assert "LABDEX_AUTH_TRUSTED_PROXIES" in caplog.text


def test_api_docs_send_the_csrf_header(client):
    r = client.get("/api/docs")
    assert r.status_code == 200
    assert "requestInterceptor" in r.text and "X-Labdex-CSRF" in r.text
