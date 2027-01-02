import threading
from pathlib import Path

import yaml
from sqlalchemy import event
from sqlmodel import select

from app.collectors.base import CollectedEntity, CollectResult
from app.config import SourceConfig
from app.core.analysis.compare import compare_scans
from app.core.scan.run import run_scan
from app.models import Change, Entity, EntitySnapshot, Relation, Scan

DEMO = [SourceConfig(name="demo", type="demo")]


def test_first_scan_adds_everything(session):
    scan = run_scan(session, DEMO)
    assert scan.status == "ok"
    entities = session.exec(select(Entity)).all()
    assert len(entities) == 30
    changes = session.exec(select(Change).where(Change.scan_id == scan.id)).all()
    assert {c.kind for c in changes} == {"added"}
    assert len(session.exec(select(Relation)).all()) == 29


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
    # The domain that pointed at vaultwarden now has an upstream nobody answers.
    assert by_name["vault.home.example"].kind == "modified"
    assert len(rows) == 3


def test_failing_source_does_not_mark_entities_removed(session):
    run_scan(session, DEMO)
    broken = [SourceConfig(name="demo", type="demo", options={"file": "/does/not/exist.yaml"})]
    scan = run_scan(session, broken)
    assert scan.status == "failed"
    assert session.exec(select(Change).where(Change.scan_id == scan.id)).all() == []


def _write(tmp_path, name, data):
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump(data))
    return SourceConfig(name=name, type="demo", options={"file": str(path)})


def _docker(name, container, ip):
    return {
        "entities": [
            {"kind": "docker_host", "id": name, "attributes": {"address": f"10.0.0.{len(name)}"}},
            {"kind": "container", "id": container, "attributes": {"network": {"ips": [ip]}}},
        ],
        "relations": [{"from": container, "to": name, "type": "runs_on"}],
    }


def _proxy(upstream_host):
    return {
        "entities": [
            {
                "kind": "domain",
                "id": "app.example",
                "attributes": {
                    "proxy": {
                        "type": "traefik",
                        "upstreams": [
                            {"url": f"http://{upstream_host}:80", "host": upstream_host, "port": 80}
                        ],
                    }
                },
            }
        ]
    }


def _domain_changes(session, scan):
    return [
        c
        for c in session.exec(select(Change).where(Change.scan_id == scan.id))
        if session.get(Entity, c.entity_id).kind == "domain"
    ]


def test_failed_source_keeps_ambiguity(tmp_path, session):
    """Same bridge IP on two hosts: when one host fails, the IP must stay ambiguous (#29)."""
    a = _write(tmp_path, "dockera", _docker("dockera", "app-a", "172.18.0.5"))
    b = _write(tmp_path, "dockerb", _docker("dockerb", "app-b", "172.18.0.5"))
    proxy = _write(tmp_path, "proxy", _proxy("172.18.0.5"))
    run_scan(session, [a, b, proxy])
    broken_b = SourceConfig(name="dockerb", type="demo", options={"file": "/missing.yaml"})
    scan = run_scan(session, [a, broken_b, proxy])
    assert scan.status == "partial"
    assert _domain_changes(session, scan) == []
    routes = session.exec(
        select(Relation).where(Relation.scan_id == scan.id, Relation.type == "routes_to")
    ).all()
    assert routes == []


def test_failed_source_keeps_route(tmp_path, session):
    a = _write(tmp_path, "dockera", _docker("dockera", "app-a", "172.18.0.5"))
    b = _write(tmp_path, "dockerb", _docker("dockerb", "app-b", "172.18.0.9"))
    proxy = _write(tmp_path, "proxy", _proxy("app-b"))
    first = run_scan(session, [a, b, proxy])
    target = session.exec(select(Entity).where(Entity.external_id == "app-b")).one()
    broken_b = SourceConfig(name="dockerb", type="demo", options={"file": "/missing.yaml"})
    scan = run_scan(session, [a, broken_b, proxy])
    assert _domain_changes(session, scan) == []
    for s in (first, scan):
        routes = session.exec(
            select(Relation).where(Relation.scan_id == s.id, Relation.type == "routes_to")
        ).all()
        assert [r.to_id for r in routes] == [target.id]


def test_item_that_returns_is_compared_with_its_last_state(session, tmp_path):
    def homelab(**images):
        return {
            "entities": [
                {"kind": "container", "id": name, "attributes": {"image": image}}
                for name, image in images.items()
            ]
        }

    run_scan(session, [_write(tmp_path, "docker", homelab(web="web:1", db="db:1"))])
    run_scan(session, [_write(tmp_path, "docker", homelab(web="web:2"))])
    scan = run_scan(session, [_write(tmp_path, "docker", homelab(web="web:2", db="db:2"))])
    changes = session.exec(select(Change).where(Change.scan_id == scan.id)).all()
    assert [(c.kind, c.diff) for c in changes] == [
        ("modified", {"image": {"old": "db:1", "new": "db:2"}})
    ]


BROKEN = SourceConfig(name="docker", type="demo", options={"file": "/missing.yaml"})


def _containers(tmp_path, *names):
    return _write(
        tmp_path,
        "docker",
        {"entities": [{"kind": "container", "id": n, "attributes": {"image": n}} for n in names]},
    )


def _kinds(session, scan):
    rows = session.exec(select(Change, Entity).join(Entity).where(Change.scan_id == scan.id))
    return [(c.kind, e.external_id) for c, e in rows]


def test_item_that_goes_while_its_source_fails_is_removed_later(session, tmp_path):
    run_scan(session, [_containers(tmp_path, "web", "db")])
    assert _kinds(session, run_scan(session, [BROKEN])) == []
    assert _kinds(session, run_scan(session, [BROKEN])) == []
    assert _kinds(session, run_scan(session, [_containers(tmp_path, "web")])) == [("removed", "db")]
    assert _kinds(session, run_scan(session, [_containers(tmp_path, "web")])) == []


def test_interrupted_scan_is_dropped_and_hides_no_change(session, tmp_path):
    run_scan(session, [_containers(tmp_path, "web", "db")])
    session.add(Scan())  # Labdex was stopped in the middle of this one
    session.commit()
    scan = run_scan(session, [_containers(tmp_path, "web")])
    assert _kinds(session, scan) == [("removed", "db")]
    assert {s.status for s in session.exec(select(Scan))} == {"ok"}


def test_unchanged_item_that_returns_is_added_again(session, tmp_path):
    run_scan(session, [_containers(tmp_path, "web", "db")])
    run_scan(session, [_containers(tmp_path, "web")])
    scan = run_scan(session, [_containers(tmp_path, "web", "db")])
    assert _kinds(session, scan) == [("added", "db")]


def test_item_is_not_added_again_after_its_source_failed(session, tmp_path):
    run_scan(session, [_containers(tmp_path, "web")])
    run_scan(session, [BROKEN])
    assert _kinds(session, run_scan(session, [_containers(tmp_path, "web")])) == []


def test_source_taken_out_of_the_config_is_removed_once(session, tmp_path):
    run_scan(session, [_containers(tmp_path, "web")])
    run_scan(session, [BROKEN])  # it failed before it was taken out
    assert _kinds(session, run_scan(session, [])) == [("removed", "web")]
    assert _kinds(session, run_scan(session, [])) == []
    assert _kinds(session, run_scan(session, [_containers(tmp_path, "web")])) == [("added", "web")]


def test_removal_and_return_around_a_source_out_of_the_config(session, tmp_path):
    both = _containers(tmp_path, "web", "db")
    run_scan(session, [both])
    assert len(_kinds(session, run_scan(session, []))) == 2
    # It is back in the config, but cannot be read at first.
    assert _kinds(session, run_scan(session, [BROKEN])) == []
    # Only one item is still there: the other one is not removed a second time.
    assert _kinds(session, run_scan(session, [_containers(tmp_path, "web")])) == [("added", "web")]


def test_scan_does_not_read_the_history(engine, session):
    """The work of a scan must not grow with the number of scans that are kept."""
    statements, loaded = [], []
    event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))

    def on_load(snapshot, _):
        loaded.append(snapshot.id)

    def cost():
        statements.clear()
        loaded.clear()
        run_scan(session, DEMO)
        session.expunge_all()
        return len(statements)

    event.listen(EntitySnapshot, "load", on_load)
    try:
        cost()
        second = cost()
        for _ in range(4):
            cost()
        assert cost() == second
        assert loaded == []  # nothing changed, so no old attributes are needed
    finally:
        event.remove(EntitySnapshot, "load", on_load)


def test_sources_are_read_at_the_same_time(session, monkeypatch):
    both = threading.Barrier(2, timeout=5)

    class Slow:
        def collect(self, source):
            both.wait()  # raises unless the other source is being read as well
            if source.name == "broken":
                raise ValueError("no answer")
            return CollectResult([CollectedEntity("node", "pve", "pve")])

    monkeypatch.setattr("app.core.scan.run.get_collector", lambda _: Slow())
    scan = run_scan(session, [SourceConfig(name=n, type="x") for n in ("broken", "pve")])
    assert scan.status == "partial"
    assert scan.errors == ["broken: no answer"]


def test_renewed_dhcp_lease_is_no_change(session, tmp_path):
    def scan(expires, ip="10.0.10.143"):
        lease = {"ip": ip, "hostname": "macbook", "static": False, "expires": expires}
        data = {"entities": [{"kind": "dhcp_lease", "id": "aa:bb", "attributes": {"dhcp": lease}}]}
        return run_scan(session, [_write(tmp_path, "adguard", data)])

    def changes(of):
        return session.exec(select(Change).where(Change.scan_id == of.id)).all()

    first = scan("2026-12-02T08:00:00Z")
    renewed = scan("2026-12-03T08:00:00Z")
    assert changes(renewed) == []
    assert compare_scans(session, first, renewed) == []
    moved = scan("2026-12-04T08:00:00Z", ip="10.0.10.144")
    assert [c.diff for c in changes(moved)] == [
        {"dhcp.ip": {"old": "10.0.10.143", "new": "10.0.10.144"}}
    ]

    # A hash stored before the expiry time counted as a reading differs from today's.
    stored = session.exec(select(EntitySnapshot).where(EntitySnapshot.scan_id == moved.id)).one()
    stored.hash = "made before the update"
    session.add(stored)
    session.commit()
    upgraded = scan("2026-12-05T08:00:00Z", ip="10.0.10.144")
    assert changes(upgraded) == []
    assert compare_scans(session, moved, upgraded) == []


def test_restart_is_no_change(session, tmp_path):
    def scan(started, ip, state="running"):
        container = {
            "runtime": {
                "state": state,
                "health": "starting" if started.endswith("9") else "healthy",
                "started_at": started,
                "restart_count": int(started[-1]),
            },
            "network": {"ports": ["80:80/tcp"], "ips": [ip]},
        }
        service = {"unit": {"origin": "custom", "started_at": started}}
        data = {
            "entities": [
                {"kind": "container", "id": "web", "attributes": container},
                {"kind": "systemd_service", "id": "backup", "attributes": service},
            ]
        }
        return run_scan(session, [_write(tmp_path, "docker-01", data)])

    def diffs(of):
        return [c.diff for c in session.exec(select(Change).where(Change.scan_id == of.id)).all()]

    scan("2026-12-02T08:00:01", "172.18.0.2")
    assert diffs(scan("2026-12-03T08:00:09", "172.18.0.3")) == []
    stopped = scan("2026-12-03T08:00:09", "172.18.0.3", state="exited")
    assert diffs(stopped) == [{"runtime.state": {"old": "running", "new": "exited"}}]


def test_unread_item_keeps_what_was_known(session, monkeypatch):
    """A Proxmox node that is off: its guests exist, but only their status is known."""
    vm = {"vmid": 101, "status": "running", "cores": 4}
    answers = [
        [CollectedEntity("vm", "101", "docker-01", dict(vm))],
        [
            CollectedEntity("vm", "101", "", {"vmid": 101, "status": "stopped"}, unread=True),
            CollectedEntity("vm", "102", "", {"vmid": 102, "status": "stopped"}, unread=True),
        ],
        [CollectedEntity("vm", "101", "docker-01", dict(vm))],
    ]

    class Cluster:
        def collect(self, source):
            return CollectResult(entities=answers.pop(0))

    monkeypatch.setattr("app.core.scan.run.get_collector", lambda _type: Cluster())
    source = [SourceConfig(name="pve", type="proxmox")]

    def changes(of):
        found = session.exec(select(Change).where(Change.scan_id == of.id)).all()
        return {session.get(Entity, c.entity_id).name: (c.kind, c.diff) for c in found}

    run_scan(session, source)
    off = changes(run_scan(session, source))
    assert off["docker-01"] == (
        "modified",
        {"status": {"old": "running", "new": "stopped"}},
    )
    assert off["102"][0] == "added"
    vms = session.exec(select(Entity).where(Entity.external_id == "101")).all()
    assert [e.name for e in vms] == ["docker-01"]
    back = changes(run_scan(session, source))
    assert back["docker-01"][1] == {"status": {"old": "stopped", "new": "running"}}
