"""#92: Prometheus metrics."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import settings
from app.core import pipeline
from app.core.metrics import render_metrics
from app.models import Entity, EntitySnapshot, Scan, ScanSource

TOKEN = "made-up-token-for-the-tests-0123456789"
START = datetime(2026, 1, 2, 3, 0, tzinfo=UTC)
LINE = re.compile(
    r'labdex_[a-z_]+(\{[a-z]+="(?:[^"\\\n]|\\.)*"(,[a-z]+="(?:[^"\\\n]|\\.)*")*\})? [0-9.e+]+'
)


@pytest.fixture
def metrics(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "metrics", True)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return client


def add_scan(session, day, status="ok", **sources):
    start = START + timedelta(days=day)
    scan = Scan(started_at=start, finished_at=start + timedelta(seconds=90), status=status)
    session.add(scan)
    session.commit()
    for name, state in sources.items():
        session.add(ScanSource(scan_id=scan.id, source=name, status=state, seconds=1.5))
    session.commit()
    return scan


def test_off_by_default(client):
    assert client.get("/metrics").status_code == 404


def test_demo_metrics_are_valid_text(metrics):
    r = metrics.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    assert r.text.endswith("\n")
    lines = r.text.splitlines()
    names = [line.split()[2] for line in lines if line.startswith("# TYPE")]
    assert len(names) == len(set(names))
    samples = [line for line in lines if not line.startswith("#")]
    assert all(LINE.fullmatch(s) for s in samples), samples
    assert 'labdex_source_up{source="demo"} 1' in samples
    assert 'labdex_last_scan_status{status="ok"} 1' in samples
    kinds = [s for s in samples if s.startswith("labdex_entities{")]
    total = sum(float(s.split()[-1]) for s in kinds)
    assert total == len(metrics.get("/api/entities").json())


def test_a_failed_source_keeps_its_last_success(session, tmp_path):
    add_scan(session, 0, pve="ok", dns="ok")
    add_scan(session, 1, status="partial", pve="ok", dns="failed")
    text = render_metrics(session, tmp_path / "labdex.db")
    first, second = (int((START + timedelta(days=d, seconds=90)).timestamp()) for d in (0, 1))
    assert 'labdex_source_up{source="pve"} 1' in text
    assert 'labdex_source_up{source="dns"} 0' in text
    assert f'labdex_source_last_success_timestamp_seconds{{source="dns"}} {first}.0' in text
    assert f'labdex_source_last_success_timestamp_seconds{{source="pve"}} {second}.0' in text
    assert f"labdex_last_scan_timestamp_seconds {second}.0" in text
    assert "labdex_last_scan_duration_seconds 90.0" in text
    assert 'labdex_last_scan_status{status="partial"} 1' in text
    assert "labdex_scans_stored 2" in text
    assert "database_size" not in text  # no file here


def test_a_source_that_was_removed_is_gone(session, tmp_path):
    add_scan(session, 0, old="ok")
    add_scan(session, 1, new="ok")
    assert 'source="old"' not in render_metrics(session, tmp_path / "labdex.db")


def test_a_scan_in_progress_does_not_count(session, tmp_path):
    scan = add_scan(session, 0, pve="ok")
    entity = Entity(source="pve", kind="vm", external_id="1", name="media")
    session.add(entity)
    session.commit()
    session.add(EntitySnapshot(entity_id=entity.id, scan_id=scan.id, hash="x"))
    session.add(Scan())
    session.commit()
    with pipeline._lock:
        text = render_metrics(session, tmp_path / "labdex.db")
    assert "labdex_scan_running 1" in text
    assert 'labdex_last_scan_status{status="ok"} 1' in text
    assert 'labdex_entities{kind="vm"} 1' in text


def test_before_the_first_scan(session, tmp_path):
    db = tmp_path / "labdex.db"
    db.write_bytes(b"x" * 10)
    text = render_metrics(session, db)
    assert "labdex_scans_stored 0" in text
    assert "labdex_database_size_bytes 10" in text
    assert "last_scan" not in text


def test_label_values_are_escaped(session, tmp_path):
    add_scan(session, 0, **{'a"b\\c\nd': "ok"})
    text = render_metrics(session, tmp_path / "labdex.db")
    assert r'labdex_source_up{source="a\"b\\c\nd"} 1' in text


def test_a_login_guards_the_metrics(metrics, monkeypatch):
    monkeypatch.setattr(settings, "auth", "password")
    monkeypatch.setattr(settings, "password_hash", auth.hash_password("pw"))
    monkeypatch.setattr(settings, "api_token", TOKEN)
    script = TestClient(metrics.app)
    assert script.get("/metrics").status_code == 401
    ok = script.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200
