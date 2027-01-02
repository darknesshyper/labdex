import pytest
from sqlmodel import select

from app.config import SourceConfig
from app.core import pipeline
from app.core.pipeline import ScanRunning, run_pipeline
from app.models import Scan

DEMO = [SourceConfig(name="demo", type="demo")]


def test_pipeline_runs_a_scan(session):
    scan = run_pipeline(session, DEMO)
    assert scan.status == "ok"
    assert not pipeline.scan_running()


def test_second_scan_is_refused_while_one_runs(session):
    with pipeline._lock, pytest.raises(ScanRunning):
        run_pipeline(session, DEMO)


def test_lock_is_released_when_a_step_fails(session, monkeypatch):
    def boom(*_args):
        raise RuntimeError("disk full")

    monkeypatch.setattr(pipeline, "prune_scans", boom)
    with pytest.raises(RuntimeError):
        run_pipeline(session, DEMO)
    assert not pipeline.scan_running()


def test_api_answers_409_while_a_scan_runs(client):
    with pipeline._lock:
        r = client.post("/api/scans")
    assert r.status_code == 409
    assert client.post("/api/scans").status_code == 200


def test_scheduled_scan_skips_while_a_scan_runs(client, caplog):
    from app.main import scheduled_scan

    with pipeline._lock, caplog.at_level("INFO", logger="labdex"):
        scheduled_scan()
    assert "another scan is still running" in caplog.text


def test_missing_config_file_after_a_scan_changes_nothing(client, session, monkeypatch, tmp_path):
    from app.config import settings
    from app.main import scheduled_scan

    path = tmp_path / "config.yaml"
    monkeypatch.setattr(settings, "demo", False)
    monkeypatch.setattr(settings, "config_file", path)
    # Without a file from the start, also after trying the demo, there is nothing to lose.
    assert client.post("/api/scans").status_code == 200

    run_pipeline(session, [SourceConfig(name="homelab", type="demo")])
    session.add(Scan(status="running"))  # cut off by a restart before it read a source
    session.commit()
    scans = len(session.exec(select(Scan)).all())
    r = client.post("/api/scans")
    assert r.status_code == 400
    assert "config.yaml: not found" in r.json()["detail"]
    scheduled_scan()
    session.expire_all()
    assert len(session.exec(select(Scan)).all()) == scans

    path.write_text("sources: []\n")  # all sources taken out on purpose
    assert client.post("/api/scans").status_code == 200
