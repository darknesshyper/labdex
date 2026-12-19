import pytest

from app.config import SourceConfig
from app.core import pipeline
from app.core.pipeline import ScanRunning, run_pipeline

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
