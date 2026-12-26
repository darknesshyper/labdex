"""#72: old scans are pruned, but nothing that is still needed."""

from datetime import timedelta

import yaml
from sqlmodel import func, select

from app.config import SourceConfig
from app.core.scan.retention import prune_scans
from app.core.scan.run import run_scan
from app.models import Change, Entity, EntitySnapshot, Relation, Scan, now


def _source(tmp_path, name, containers):
    data = {
        "entities": [
            {"kind": "docker_host", "id": name, "attributes": {}},
            *({"kind": "container", "id": c, "attributes": {}} for c in containers),
        ],
        "relations": [{"from": c, "to": name, "type": "runs_on"} for c in containers],
    }
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump(data))
    return SourceConfig(name=name, type="demo", options={"file": str(path)})


def _age(session, scan, days):
    scan.started_at = now() - timedelta(days=days)
    session.add(scan)
    session.commit()


def _count(session, model):
    return session.exec(select(func.count()).select_from(model)).one()


def test_old_scans_are_deleted_with_their_rows(tmp_path, session):
    src = _source(tmp_path, "docker", ["a"])
    scans = [run_scan(session, [src]) for _ in range(5)]
    for s in scans[:3]:
        _age(session, s, 400)
    assert prune_scans(session, keep_days=180, keep_min=2) == 3
    left = {s.id for s in session.exec(select(Scan)).all()}
    assert left == {scans[3].id, scans[4].id}
    for model in (EntitySnapshot, Relation, Change):
        ids = set(session.exec(select(model.scan_id)).all())
        assert ids <= left


def test_keep_min_wins_over_age(tmp_path, session):
    src = _source(tmp_path, "docker", ["a"])
    for _ in range(3):
        _age(session, run_scan(session, [src]), 400)
    assert prune_scans(session, keep_days=180, keep_min=3) == 0
    assert _count(session, Scan) == 3


def test_last_state_of_removed_entity_is_kept(tmp_path, session):
    first = run_scan(session, [_source(tmp_path, "docker", ["gone"])])
    for _ in range(3):
        run_scan(session, [_source(tmp_path, "docker", [])])
    for s in session.exec(select(Scan)).all():
        _age(session, s, 400)
    prune_scans(session, keep_days=180, keep_min=1)
    gone = session.exec(select(Entity).where(Entity.external_id == "gone")).one()
    assert session.exec(select(EntitySnapshot).where(EntitySnapshot.entity_id == gone.id)).first()
    assert session.get(Scan, first.id) is not None


def test_zero_days_keeps_everything(tmp_path, session):
    src = _source(tmp_path, "docker", ["a"])
    for _ in range(3):
        _age(session, run_scan(session, [src]), 4000)
    assert prune_scans(session, keep_days=0, keep_min=1) == 0
    assert _count(session, Scan) == 3


def test_many_deletions_vacuum(tmp_path, session):
    src = _source(tmp_path, "docker", ["a"])
    for _ in range(23):
        _age(session, run_scan(session, [src]), 400)
    assert prune_scans(session, keep_days=180, keep_min=2) == 21
    assert _count(session, Scan) == 2


def test_source_results_go_with_their_scan_but_the_last_read_stays(tmp_path, session):
    from app.models import ScanSource

    read = run_scan(session, [_source(tmp_path, "docker", ["a"])])
    broken = SourceConfig(name="docker", type="demo", options={"file": "/missing.yaml"})
    for _ in range(3):
        run_scan(session, [broken])
    for s in session.exec(select(Scan)).all():
        _age(session, s, 400)
    prune_scans(session, keep_days=180, keep_min=1)
    scans = {r.scan_id for r in session.exec(select(ScanSource))}
    assert scans == {read.id, max(s.id for s in session.exec(select(Scan)))}
