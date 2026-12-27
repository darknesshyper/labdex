"""The response models (#135) describe the answers exactly: nothing is dropped or added.

Each answer is compared with what the code behind the route returns, for every entity and
runbook of the demo homelab.
"""

import json
from pathlib import Path

from fastapi.encoders import jsonable_encoder
from sqlmodel import Session

from app import db
from app.api import routes
from app.config import settings
from app.core.analysis.inventory import Inventory
from app.core.analysis.runbook import build_runbook, stored_tasks
from app.core.scan import sources

OPENAPI = Path(__file__).parents[2] / "frontend" / "src" / "lib" / "openapi.json"


def _covers(got, raw, where="$"):
    """Everything in raw is in got with the same value; got may only add empty optional keys
    (an older scan can lack them, and the model fills in null)."""
    if isinstance(raw, dict):
        assert isinstance(got, dict), where
        for key, value in raw.items():
            assert key in got, f"{where}.{key} dropped"
            _covers(got[key], value, f"{where}.{key}")
        for key in set(got) - set(raw):
            assert got[key] in (None, [], {}), f"{where}.{key} added"
    elif isinstance(raw, list):
        assert isinstance(got, list) and len(got) == len(raw), where
        for i, (g, r) in enumerate(zip(got, raw, strict=True)):
            _covers(g, r, f"{where}[{i}]")
    else:
        assert got == raw, where


def _same(response, raw):
    assert response.status_code == 200, response.text
    _covers(response.json(), json.loads(json.dumps(jsonable_encoder(raw))))


def test_entity_details_and_runbooks(client):
    with Session(db.get_engine()) as session:
        inv = Inventory(session)
        for entity_id in inv.entities:
            raw = routes.get_entity(entity_id, session)
            _same(client.get(f"/api/entities/{entity_id}"), raw)
        for host in inv.hosts():
            raw = build_runbook(inv, host, stored_tasks(session, host.id))
            _same(client.get(f"/api/runbooks/{host.id}"), raw)


def test_network_and_sources(client):
    with Session(db.get_engine()) as session:
        _same(client.get("/api/network"), routes.network(session))
        _same(client.get("/api/sources"), sources.source_status(session, settings.load_sources()))
    ok = client.post("/api/sources/demo/test").json()
    assert ok["ok"] is True and set(ok) == {"ok", "entities", "relations", "kinds", "seconds"}
    failed = sources.test_source(type(settings.load_sources()[0])(name="x", type="nope"))
    assert set(failed) == {"ok", "error", "hint", "seconds"}


def test_openapi_schema_is_current(client):
    """frontend/src/lib/openapi.json is what the UI types are generated from; regenerate it
    with `uv run python -m app.openapi` after changing a response model."""
    from app.openapi import schema

    assert json.loads(OPENAPI.read_text()) == schema()


def test_runbook_of_an_older_guest_scan_still_answers(client):
    """A guest stored before notes, backup jobs and snapshots were read; the API must not fail."""
    from sqlmodel import select

    from app.core.analysis.inventory import latest_scan_id
    from app.models import Entity, EntitySnapshot

    with Session(db.get_engine()) as session:
        scan_id = latest_scan_id(session)
        vm = Entity(source="old", kind="vm", external_id="900", name="old-vm")
        vm.first_seen_scan = vm.last_seen_scan = scan_id
        session.add(vm)
        session.flush()
        guest = {"settings": {"name": "old-vm"}, "disks": [], "network": {}, "passthrough": {}}
        attrs = {"vmid": 900, "guest": {**guest, "cloud_init": {}}}
        session.add(EntitySnapshot(scan_id=scan_id, entity_id=vm.id, attributes=attrs, hash="x"))
        session.commit()
        vm_id = session.exec(select(Entity.id).where(Entity.name == "old-vm")).one()
    r = client.get(f"/api/runbooks/{vm_id}")
    assert r.status_code == 200, r.text
    guest = r.json()["guest"]
    assert guest["vmid"] == "900" and guest["disks"] == [] and guest["backup_jobs"] is None


def test_finding_with_a_missing_value_still_answers(client):
    """A docker-socket bind stored without a target gives a finding param of null."""
    from sqlmodel import select

    from app.core.analysis.inventory import latest_scan_id
    from app.models import Entity, EntitySnapshot

    with Session(db.get_engine()) as session:
        scan_id = latest_scan_id(session)
        ct = Entity(source="old", kind="container", external_id="c900", name="old-ct")
        ct.first_seen_scan = ct.last_seen_scan = scan_id
        session.add(ct)
        session.flush()
        binds = [{"source": "/var/run/docker.sock", "read_only": False}]
        attrs = {"storage": {"binds": binds}}
        session.add(EntitySnapshot(scan_id=scan_id, entity_id=ct.id, attributes=attrs, hash="x"))
        session.commit()
        ct_id = session.exec(select(Entity.id).where(Entity.name == "old-ct")).one()
    r = client.get(f"/api/entities/{ct_id}")
    assert r.status_code == 200, r.text
    socket = [f for f in r.json()["findings"] if f["kind"] == "docker_socket"]
    assert socket and socket[0]["params"] == {"target": None}


def test_runbook_keeps_a_numeric_job_id_and_a_missing_enabled_flag(client):
    """Hand-written inventory (demo source) can store `id: 7` and leave out `enabled`."""
    from sqlmodel import select

    from app.core.analysis.inventory import latest_scan_id
    from app.models import Entity, EntitySnapshot

    with Session(db.get_engine()) as session:
        scan_id = latest_scan_id(session)
        vm = Entity(source="old", kind="vm", external_id="901", name="job-vm")
        vm.first_seen_scan = vm.last_seen_scan = scan_id
        session.add(vm)
        session.flush()
        guest = {"settings": {"name": "job-vm"}, "disks": [], "network": {}, "passthrough": {}}
        guest["cloud_init"] = {}
        attrs = {"vmid": 901, "guest": guest, "backup_jobs": [{"id": 7, "certain": True}]}
        session.add(EntitySnapshot(scan_id=scan_id, entity_id=vm.id, attributes=attrs, hash="x"))
        session.commit()
        vm_id = session.exec(select(Entity.id).where(Entity.name == "job-vm")).one()
    r = client.get(f"/api/runbooks/{vm_id}")
    assert r.status_code == 200, r.text
    job = r.json()["guest"]["backup_jobs"][0]
    assert job["id"] == 7 and job["enabled"] is False
