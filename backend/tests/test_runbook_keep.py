"""#48: a partial scan never replaces a complete runbook in the export."""

from datetime import UTC, datetime, timedelta

import yaml
from sqlmodel import Session, select

from app import db
from app.config import SourceConfig
from app.core.analysis.runbook import refresh_runbook_snapshots
from app.core.output.export import build_export, handbook_file
from app.core.scan.run import run_scan
from app.models import Entity, RunbookSnapshot


def _source(tmp_path, name, containers):
    data = {
        "entities": [
            {"kind": "docker_host", "id": name, "attributes": {"address": f"10.0.0.{len(name)}"}},
            *({"kind": "container", "id": c, "attributes": {}} for c in containers),
        ],
        "relations": [{"from": c, "to": name, "type": "runs_on"} for c in containers],
    }
    path = tmp_path / f"{name}.yaml"
    path.write_text(yaml.safe_dump(data))
    return SourceConfig(name=name, type="demo", options={"file": str(path)})


def _broken(name):
    return SourceConfig(name=name, type="demo", options={"file": "/missing.yaml"})


def test_failed_source_keeps_its_hosts_runbook(tmp_path, session):
    a = _source(tmp_path, "dockera", ["app-a"])
    b = _source(tmp_path, "dockerb", ["app-b"])
    first = run_scan(session, [a, b])
    build_export(session)

    a2 = _source(tmp_path, "dockera", ["app-a", "app-new"])
    partial = run_scan(session, [a2, _broken("dockerb")])
    assert partial.status == "partial"
    files = build_export(session)

    # The healthy host is refreshed and complete.
    assert "app-new" in files["runbook/dockera.md"]
    assert "Incomplete" not in files["runbook/dockera.md"]
    assert "Kept from" not in files["runbook/dockera.md"]
    # The host whose source failed keeps its last complete runbook, and says so.
    kept = files["runbook/dockerb.md"]
    assert "app-b" in kept
    assert f"Kept from scan {first.id}" in kept
    assert "`dockerb`" in kept
    assert "Incomplete" not in kept
    assert "Outdated" not in kept
    assert "runbook/dockerb.md" in files["README.md"]

    # Once the source is back, the runbook is fresh again.
    run_scan(session, [a2, b])
    files = build_export(session)
    assert "Kept from" not in files["runbook/dockerb.md"]


def test_old_kept_runbook_is_flagged(tmp_path, session):
    b = _source(tmp_path, "dockerb", ["app-b"])
    run_scan(session, [b])
    build_export(session)
    snap = session.exec(select(RunbookSnapshot)).one()
    snap.scan_started_at = datetime.now(UTC) - timedelta(days=30)
    session.add(snap)
    session.commit()
    run_scan(session, [_broken("dockerb"), _source(tmp_path, "other", [])])
    assert "Outdated" in build_export(session)["runbook/dockerb.md"]


def test_partial_scan_without_kept_runbook_warns(tmp_path, session):
    run_scan(session, [_source(tmp_path, "dockera", ["app-a"]), _broken("dockerb")])
    files = build_export(session)
    # The sources of a host are only known from a complete scan: warn, and keep nothing yet.
    assert "Incomplete" in files["runbook/dockera.md"]
    assert session.exec(select(RunbookSnapshot)).all() == []


def test_removed_host_drops_its_kept_runbook(tmp_path, session):
    run_scan(session, [_source(tmp_path, "dockera", []), _source(tmp_path, "dockerb", [])])
    build_export(session)
    assert len(session.exec(select(RunbookSnapshot)).all()) == 2
    run_scan(session, [_source(tmp_path, "dockera", [])])
    files = build_export(session)
    assert "runbook/dockerb.md" not in files
    assert len(session.exec(select(RunbookSnapshot)).all()) == 1


def _proxy(tmp_path, upstream):
    data = {
        "entities": [
            {
                "kind": "domain",
                "id": "app.example",
                "attributes": {
                    "proxy": {
                        "type": "traefik",
                        "upstreams": [
                            {"url": f"http://{upstream}:80", "host": upstream, "port": 80}
                        ],
                    }
                },
            }
        ]
    }
    path = tmp_path / "proxy.yaml"
    path.write_text(yaml.safe_dump(data))
    return SourceConfig(name="proxy", type="demo", options={"file": str(path)})


def test_failed_proxy_keeps_the_routes(tmp_path, session):
    a = _source(tmp_path, "dockera", ["app-a"])
    run_scan(session, [a, _proxy(tmp_path, "app-a")])
    assert "app.example" in build_export(session)["runbook/dockera.md"]
    run_scan(session, [a, _broken("proxy")])
    kept = build_export(session)["runbook/dockera.md"]
    assert "app.example" in kept
    assert "`proxy`" in kept


def _scan(session, status, errors, entities, relations):
    from app.models import EntitySnapshot, Relation, Scan, ScanSource

    scan = Scan(status=status, errors=errors)
    session.add(scan)
    session.flush()
    for error in errors:
        name, _, message = error.partition(": ")
        session.add(ScanSource(scan_id=scan.id, source=name, status="failed", error=message))
    ids = {}
    for source, kind, name in entities:
        e = session.exec(
            select(Entity).where(Entity.source == source, Entity.external_id == name)
        ).first() or Entity(
            source=source,
            kind=kind,
            external_id=name,
            name=name,
            first_seen_scan=scan.id,
            last_seen_scan=scan.id,
        )
        session.add(e)
        session.flush()
        session.add(EntitySnapshot(scan_id=scan.id, entity_id=e.id, attributes={}, hash="x"))
        ids[name] = e.id
    for a, b in relations:
        session.add(Relation(scan_id=scan.id, from_id=ids[a], to_id=ids[b], type="runs_on"))
    session.commit()
    refresh_runbook_snapshots(session)  # as run_scan does at its end


def test_host_on_a_missing_guest_is_not_doubled(session):
    """Proxmox fails: the VM is gone from the scan and its Docker host looks standalone."""
    vm = ("pve", "vm", "vm1")
    docker = [("dk", "docker_host", "vm1-docker"), ("dk", "container", "app")]
    _scan(session, "ok", [], [vm, *docker], [("vm1-docker", "vm1"), ("app", "vm1-docker")])
    build_export(session)
    _scan(session, "partial", ["pve: down"], docker, [("app", "vm1-docker")])
    files = build_export(session)
    assert sorted(p for p in files if p.startswith("runbook/")) == ["runbook/vm1.md"]
    assert "Kept from" in files["runbook/vm1.md"]


def test_runbook_list_does_not_double_a_host_on_a_missing_guest(client):
    vm = ("pve", "vm", "vm1")
    docker = [("dk", "docker_host", "vm1-docker"), ("dk", "container", "app")]
    with Session(db.get_engine()) as session:
        _scan(session, "ok", [], [vm, *docker], [("vm1-docker", "vm1"), ("app", "vm1-docker")])
        assert [b["name"] for b in client.get("/api/runbooks").json()] == ["vm1"]
        _scan(session, "partial", ["pve: down"], docker, [("app", "vm1-docker")])
    books = client.get("/api/runbooks").json()
    assert [(b["name"], b["kept"]) for b in books] == [("vm1", True)]

    # The page of the Docker host leads to the same runbook, and tasks stay with the guest.
    vm1 = books[0]["id"]
    with Session(db.get_engine()) as session:
        docker_host = session.exec(select(Entity.id).where(Entity.name == "vm1-docker")).one()
    url = f"/api/runbooks/{docker_host}"
    assert client.get(url).json()["host"]["id"] == vm1
    client.put(f"{url}/tasks", json={"text": "Call the provider"})
    (task,) = [t for t in client.get(f"/api/runbooks/{vm1}").json()["tasks"] if t["custom"]]
    left = client.delete(f"{url}/tasks", params={"key": task["key"]}).json()["tasks"]
    assert not any(t["custom"] for t in left)


def test_snapshot_without_members_still_exports(tmp_path, session):
    # A snapshot row from an adopted database may have no members (NULL).
    b = _source(tmp_path, "dockerb", ["app-b"])
    run_scan(session, [b])
    build_export(session)
    for snap in session.exec(select(RunbookSnapshot)).all():
        snap.members = None
        session.add(snap)
    session.commit()
    run_scan(session, [_broken("dockerb")])
    files = build_export(session)
    assert "app-b" in files["runbook/dockerb.md"]


def test_export_does_not_write_to_the_database(tmp_path, session):
    """#129: downloading the export or the handbook only reads."""
    from sqlalchemy import event

    a = _source(tmp_path, "dockera", ["app-a"])
    run_scan(session, [a, _source(tmp_path, "dockerb", ["app-b"])])
    run_scan(session, [a, _broken("dockerb")])
    writes = []

    def record(_conn, _cursor, statement, *_args):
        if not statement.lstrip().upper().startswith(("SELECT", "PRAGMA")):
            writes.append(statement)

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        files = build_export(session)
        handbook = handbook_file(session)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert "Kept from" in files["runbook/dockerb.md"]
    assert "Kept from" not in files["runbook/dockera.md"]
    assert handbook == files["handbook.html"]
    assert writes == []


def test_a_part_the_source_could_not_read_is_kept(tmp_path, session):
    """The Proxmox source answers, but not for the storages of the node."""

    def scan(node_storage):
        disk = {"key": "scsi0", "storage": "tank", "value": "tank:vm-101-disk-0"}
        guest = {
            "settings": {},
            "disks": [disk],
            "network": {},
            "passthrough": {},
            "cloud_init": {},
        }
        data = {
            "entities": [
                {"kind": "node", "id": "pve", "attributes": {"node_storage": node_storage}},
                {"kind": "vm", "id": "101", "attributes": {"vmid": 101, "guest": guest}},
            ],
            "relations": [{"from": "101", "to": "pve", "type": "runs_on"}],
        }
        path = tmp_path / "pve.yaml"
        path.write_text(yaml.safe_dump(data))
        run_scan(session, [SourceConfig(name="pve", type="demo", options={"file": str(path)})])
        return build_export(session)["runbook/101.md"]

    assert "rpool/data" in scan({"storages": [{"name": "tank", "location": "rpool/data"}]})
    for _ in range(2):  # also when the kept runbook itself already carries the part over
        page = scan({"storages": None, "unreadable": ["storages"]})
        assert "rpool/data" in page and "from an earlier scan" in page
    page = scan({"storages": [{"name": "tank", "location": "tank2/data"}]})
    assert "tank2/data" in page and "from an earlier scan" not in page


def test_dns_settings_survive_a_scan_that_could_not_read_them(tmp_path, session):
    def scan(**attributes):
        data = {
            "entities": [
                {"kind": "linux_host", "id": "dns-host", "attributes": {}},
                {"kind": "dns_server", "id": "ag", "attributes": attributes},
            ],
            "relations": [{"from": "ag", "to": "dns-host", "type": "runs_on"}],
        }
        path = tmp_path / "dns.yaml"
        path.write_text(yaml.safe_dump(data))
        run_scan(session, [SourceConfig(name="dns", type="demo", options={"file": str(path)})])
        files = build_export(session)
        return files["runbook/dns-host.md"], files["handbook.html"]

    scan(filters={"active": True, "custom_rules": "||ads.example.org^"})
    for _ in range(2):
        for page in scan(unreadable=["filters"]):
            assert "||ads.example.org^" in page and "Shown from an earlier scan" in page


def test_runbook_pages_show_the_kept_runbook_of_an_unreachable_host(tmp_path, client):
    a = _source(tmp_path, "dockera", ["app-a"])
    b = _source(tmp_path, "dockerb", ["app-b"])
    with Session(db.get_engine()) as session:
        run_scan(session, [a, b])
        hosts = {r["name"]: r for r in client.get("/api/runbooks").json()}
        assert not hosts["dockerb"]["kept"]
        client.put(
            f"/api/entities/{hosts['dockerb']['id']}/note", json={"markdown": "In the attic"}
        )
        run_scan(session, [a, _broken("dockerb")])

    hosts = {r["name"]: r for r in client.get("/api/runbooks").json()}
    assert not hosts["dockera"]["kept"]
    assert hosts["dockerb"]["kept"]
    url = f"/api/runbooks/{hosts['dockerb']['id']}"
    book = client.get(url).json()
    assert book["kept_from"]["failed"] == ["dockerb"]
    assert not book["kept_from"]["stale"]
    assert [n["markdown"] for n in book["notes"]] == ["In the attic"]
    # Its tasks can still be ticked off and added.
    book = client.put(f"{url}/tasks", json={"text": "Call the provider"}).json()
    assert "Call the provider" in [t["text"] for t in book["tasks"]]

    with Session(db.get_engine()) as session:
        run_scan(session, [a])  # taken out of the config: now it is really gone
    assert client.get(url).status_code == 404
