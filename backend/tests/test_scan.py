from pathlib import Path

import yaml
from sqlmodel import select

from app.config import SourceConfig
from app.core.scan import run_scan
from app.models import Change, Entity, Relation

DEMO = [SourceConfig(name="demo", type="demo")]


def test_first_scan_adds_everything(session):
    scan = run_scan(session, DEMO)
    assert scan.status == "ok"
    entities = session.exec(select(Entity)).all()
    assert len(entities) == 14
    changes = session.exec(select(Change).where(Change.scan_id == scan.id)).all()
    assert {c.kind for c in changes} == {"added"}
    assert len(session.exec(select(Relation)).all()) == 15


def test_second_scan_detects_modified_and_removed(session, tmp_path: Path):
    run_scan(session, DEMO)
    from app.collectors.demo import DEFAULT_FILE

    data = yaml.safe_load(DEFAULT_FILE.read_text())
    data["entities"] = [
        e for e in data["entities"] if (e["kind"], e["id"]) != ("container", "vaultwarden")
    ]
    data["relations"] = [r for r in data["relations"] if r["from"] != "vaultwarden"]
    for e in data["entities"]:
        if e["id"] == "traefik":
            e["attributes"]["image"]["reference"] = "traefik:v3.3"
    changed = tmp_path / "homelab.yaml"
    changed.write_text(yaml.safe_dump(data))

    scan = run_scan(
        session, [SourceConfig(name="demo", type="demo", options={"file": str(changed)})]
    )
    rows = session.exec(select(Change, Entity).join(Entity).where(Change.scan_id == scan.id)).all()
    by_name = {e.name: c for c, e in rows}
    assert by_name["vaultwarden"].kind == "removed"
    assert by_name["traefik"].kind == "modified"
    assert by_name["traefik"].diff == {
        "image.reference": {"old": "traefik:v3.2", "new": "traefik:v3.3"}
    }
    assert len(rows) == 2


def test_failing_source_does_not_mark_entities_removed(session):
    run_scan(session, DEMO)
    broken = [SourceConfig(name="demo", type="demo", options={"file": "/does/not/exist.yaml"})]
    scan = run_scan(session, broken)
    assert scan.status == "failed"
    assert session.exec(select(Change).where(Change.scan_id == scan.id)).all() == []
