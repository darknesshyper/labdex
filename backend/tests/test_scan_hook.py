"""#91: start a scan through a webhook."""

import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlmodel import func, select

from app import auth
from app.api import hook_routes
from app.config import settings
from app.core import pipeline
from app.main import app
from app.models import Scan

TOKEN = "made-up-hook-token-for-the-tests-0123456789"
URL = "/api/hooks/scan"
BEARER = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def hook(client, monkeypatch):
    """A caller without a session or the UI's CSRF header, and a schedule that only counts."""
    monkeypatch.setattr(settings, "scan_hook_token", TOKEN)
    monkeypatch.setattr(hook_routes, "_last_start", None)
    caller = TestClient(client.app)
    caller.runs = []
    monkeypatch.setattr(client.app.state.schedule, "run_now", lambda: caller.runs.append(1))
    return caller


def test_off_without_a_token(client):
    assert client.post(URL, headers=BEARER).status_code == 404


def test_the_hook_runs_a_scan_in_the_background(client, session, monkeypatch):
    monkeypatch.setattr(settings, "scan_hook_token", TOKEN)
    monkeypatch.setattr(hook_routes, "_last_start", None)
    schedule, done = client.app.state.schedule, threading.Event()
    scan = schedule.job

    def job():
        scan()
        done.set()

    monkeypatch.setattr(schedule, "job", job)
    finished = select(func.count()).where(Scan.status == "ok")
    before = session.exec(finished).one()
    session.rollback()
    r = TestClient(client.app).post(URL, headers=BEARER)
    assert (r.status_code, r.json()) == (202, {"status": "started"})
    # The tests share one database connection, so nothing may use it until the scan is done.
    assert done.wait(10)
    assert session.exec(finished).one() == before + 1


@pytest.mark.parametrize("value", [None, "Bearer", "Bearer wrong", f"Basic {TOKEN}", TOKEN])
def test_wrong_tokens_are_refused(hook, value):
    headers = {"Authorization": value} if value else {}
    assert hook.post(URL, headers=headers).status_code == 401
    assert hook.runs == []


def test_one_scan_per_minute(hook, monkeypatch):
    assert hook.post(URL, headers=BEARER).status_code == 202
    r = hook.post(URL, headers=BEARER)
    assert r.status_code == 429
    assert 0 < int(r.headers["retry-after"]) <= 60
    monkeypatch.setattr(hook_routes, "_last_start", time.monotonic() - 61)
    assert hook.post(URL, headers=BEARER).status_code == 202
    assert len(hook.runs) == 2


def test_a_running_scan_is_not_started_twice(hook):
    with pipeline._lock:
        r = hook.post(URL, headers=BEARER)
    assert (r.status_code, r.json()) == (200, {"status": "already_running"})
    assert hook.runs == []
    # It did not count as a start either.
    assert hook.post(URL, headers=BEARER).status_code == 202


def test_the_token_is_separate_from_the_login(hook, monkeypatch):
    api_token = "made-up-api-token-for-the-tests-0123456789"
    monkeypatch.setattr(settings, "auth", "password")
    monkeypatch.setattr(settings, "password_hash", auth.hash_password("pw"))
    monkeypatch.setattr(settings, "api_token", api_token)
    assert hook.get("/api/entities", headers=BEARER).status_code == 401
    assert hook.post("/api/scans", headers=BEARER).status_code == 403
    assert hook.post(URL, headers={"Authorization": f"Bearer {api_token}"}).status_code == 401
    assert hook.post(URL, headers=BEARER).status_code == 202


def test_a_broken_config_is_reported_without_details(hook, tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("sources: made-up")
    monkeypatch.setattr(settings, "demo", False)
    monkeypatch.setattr(settings, "config_file", path)
    r = hook.post(URL, headers=BEARER)
    assert r.status_code == 400
    assert str(path) not in r.text
    assert hook.runs == []


def test_a_short_token_stops_the_start(engine, monkeypatch):
    monkeypatch.setattr(settings, "scan_hook_token", "short")
    with pytest.raises(RuntimeError, match="LABDEX_SCAN_HOOK_TOKEN"), TestClient(app):
        pass
