"""The shared view of a scan (#132): an entity belongs to a scan through its snapshot."""

from app.core.analysis.inventory import Inventory, latest_scan
from app.core.analysis.search import search
from app.core.output.export import build_export
from app.models import Entity, EntitySnapshot, Relation, Scan


def _two_hosts_and_a_running_scan(session):
    """Scan 1 finished and saw a VM and a Docker host on it; scan 2 is still running and has
    already marked the Docker host as seen."""
    done = Scan(status="ok")
    session.add(done)
    session.flush()
    vm = Entity(source="pve", kind="vm", external_id="100", name="vm1", last_seen_scan=done.id)
    dk = Entity(source="dk", kind="docker_host", external_id="d", name="vm1-docker")
    session.add_all([vm, dk])
    session.flush()
    for e in (vm, dk):
        session.add(EntitySnapshot(scan_id=done.id, entity_id=e.id, attributes={}, hash="x"))
    session.add(Relation(scan_id=done.id, from_id=dk.id, to_id=vm.id, type="runs_on"))
    running = Scan(status="running")
    session.add(running)
    session.flush()
    dk.last_seen_scan = running.id
    session.add(dk)
    session.commit()
    return done, vm, dk


def test_a_running_scan_is_not_the_latest(session):
    done, _, _ = _two_hosts_and_a_running_scan(session)
    assert latest_scan(session).id == done.id


def test_membership_comes_from_snapshots(session):
    done, vm, dk = _two_hosts_and_a_running_scan(session)
    inv = Inventory(session)
    assert set(inv.entities) == {vm.id, dk.id}
    assert inv.targets(dk.id, "runs_on") == [vm.id]
    assert [r["entity"]["name"] for r in search(session, done.id, "vm1")] == ["vm1", "vm1-docker"]
    assert "docker_host/vm1-docker.md" in build_export(session)


def test_relations_to_unseen_entities_stay_but_are_not_shown(session):
    done, vm, dk = _two_hosts_and_a_running_scan(session)
    gone = Entity(source="pve", kind="vm", external_id="101", name="vm2", last_seen_scan=0)
    session.add(gone)
    session.flush()
    session.add(Relation(scan_id=done.id, from_id=dk.id, to_id=gone.id, type="runs_on"))
    session.commit()
    inv = Inventory(session)
    assert len(inv.relations) == 2
    assert [(r.from_id, r.to_id) for r in inv.shown_relations()] == [(dk.id, vm.id)]


def test_entities_and_topology_use_the_same_view(client, session):
    topology = client.get("/api/topology").json()
    entities = client.get("/api/entities").json()
    assert sorted(n["id"] for n in topology["nodes"]) == sorted(e["id"] for e in entities)
    assert topology["scan_id"] == latest_scan(session).id
    vms = client.get("/api/entities", params={"kind": "vm"}).json()
    assert vms and all(e["kind"] == "vm" for e in vms)
