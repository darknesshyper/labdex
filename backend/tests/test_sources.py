"""#73: source status and connection test, never leaking options."""

import yaml

from app.config import SourceConfig
from app.core.scan import sources as src
from app.core.scan.run import run_scan
from app.models import Scan


def _demo(tmp_path, name, ids):
    path = tmp_path / f"{name}.yaml"
    path.write_text(
        yaml.safe_dump({"entities": [{"kind": "container", "id": i} for i in ids], "relations": []})
    )
    return SourceConfig(name=name, type="demo", options={"file": str(path), "token": "s3cret"})


def test_status_reports_ok_error_and_unknown(tmp_path, session):
    good = _demo(tmp_path, "good", ["a", "b"])
    bad = SourceConfig(name="bad", type="demo", options={"file": "/missing.yaml"})
    run_scan(session, [good, bad])
    new = _demo(tmp_path, "new", ["c"])
    off = SourceConfig(name="off", type="demo", enabled=False)
    rows = {r["name"]: r for r in src.source_status(session, [good, bad, new, off])}
    assert rows["good"]["state"] == "ok"
    assert rows["good"]["entities"] == 2
    assert rows["good"]["last_success"] is not None
    assert rows["bad"]["state"] == "error"
    assert rows["bad"]["hint"] == "not_found"
    assert rows["bad"]["error_scan"] is not None  # the UI says which scan failed
    assert rows["good"]["error_scan"] is None
    assert rows["new"]["state"] == "unknown"
    assert rows["off"]["state"] == "disabled"
    assert "s3cret" not in str(rows)


def test_connection_test_stores_nothing(tmp_path, session):
    result = src.test_source(_demo(tmp_path, "good", ["a", "b"]))
    assert result["ok"] and result["entities"] == 2 and result["kinds"] == {"container": 2}
    from sqlmodel import func, select

    from app.models import Entity

    assert session.exec(select(func.count()).select_from(Entity)).one() == 0


def test_connection_test_masks_and_hints():
    bad = SourceConfig(name="x", type="nope")
    assert src.test_source(bad)["hint"] == "unknown_type"
    assert src.hint_for("401 Client Error: Unauthorized for url: https://pve") == "auth"
    assert src.hint_for("[Errno 111] Connection refused") == "refused"
    assert src.hint_for("KeyError: 'token_value'") == "missing_option"
    assert src.hint_for("something else") is None


def test_api(client):
    rows = client.get("/api/sources").json()
    assert [r["name"] for r in rows] == ["demo"]
    assert "options" not in rows[0]
    res = client.post("/api/sources/demo/test", headers={"X-Labdex-CSRF": "1"}).json()
    assert res["ok"] and res["entities"] > 0
    assert client.post("/api/sources/nope/test", headers={"X-Labdex-CSRF": "1"}).status_code == 404


def test_empty_source_is_ok_after_scan(tmp_path, session):
    empty = _demo(tmp_path, "empty", [])
    run_scan(session, [empty])
    row = src.source_status(session, [empty])[0]
    assert row["state"] == "ok" and row["entities"] == 0 and row["last_success"] is not None


def test_scan_error_keeps_missing_option_hint(session):
    # The AdGuard options have no url: "options.url: Field required" before any request.
    broken = SourceConfig(name="broken", type="adguard_home", options={})
    run_scan(session, [broken])
    row = src.source_status(session, [broken])[0]
    assert row["state"] == "error"
    assert row["hint"] == "missing_option"


def test_running_scan_does_not_hide_last_result(tmp_path, session):
    good = _demo(tmp_path, "good", ["a"])
    bad = SourceConfig(name="bad", type="demo", options={"file": "/missing.yaml"})
    run_scan(session, [good, bad])
    session.add(Scan(status="running"))
    session.commit()
    rows = {r["name"]: r for r in src.source_status(session, [good, bad])}
    assert rows["good"]["state"] == "ok"
    assert rows["bad"]["state"] == "error"


def test_each_source_result_is_stored(tmp_path, session):
    """#131: one row per source and scan, with count and duration, not parsed from text."""
    from sqlmodel import select

    from app.core.analysis.source_results import failed_sources
    from app.models import ScanSource

    # A name with ": " in it was split wrongly when errors were parsed from text.
    odd = SourceConfig(name="lab: east", type="demo", options={"file": "/missing.yaml"})
    good = _demo(tmp_path, "lab", ["a", "b"])
    scan = run_scan(session, [good, odd])
    rows = {r.source: r for r in session.exec(select(ScanSource))}
    assert rows["lab"].status == "ok" and rows["lab"].entities == 2
    assert rows["lab"].seconds is not None
    assert rows["lab: east"].status == "failed" and "missing.yaml" in rows["lab: east"].error
    assert failed_sources(session, scan) == {"lab: east"}
    status = {r["name"]: r for r in src.source_status(session, [good, odd])}
    assert status["lab"]["state"] == "ok"
    assert status["lab: east"]["state"] == "error"
