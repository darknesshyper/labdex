"""Devices without an API, entered by hand (#98)."""

import pytest
from sqlmodel import Session, select

from app import db
from app.core.analysis.inventory import Inventory
from app.core.analysis.network import network_overview
from app.core.analysis.runbook import build_runbook, export_runbooks
from app.core.output.export import build_export
from app.core.output.export.render import _cell
from app.core.output.export.write import write_export
from app.models import Device, Entity, ManualRelation, Note, Scan, ScanSource

UPS = {"name": "ups-1", "device_type": "ups", "ips": ["10.0.10.9"], "links": ["http://10.0.10.9"]}


def _create(client, **changes):
    r = client.post("/api/devices", json={**UPS, **changes})
    assert r.status_code == 201, r.text
    return r.json()


def _relate(client, device_id, entity_id, rel="connected_to", direction="in"):
    body = {"type": rel, "direction": direction, "entity_id": entity_id}
    return client.post(f"/api/devices/{device_id}/relations", json=body)


def _ids(client, kind):
    return {e["name"]: e["id"] for e in client.get("/api/entities", params={"kind": kind}).json()}


def _impact(client, entity_id):
    detail = client.get(f"/api/entities/{entity_id}").json()
    return {d["entity"]["name"]: d for d in detail["impact"]}


def test_a_ups_shows_every_node_on_it_and_survives_scans(client):
    ups = _create(client)["id"]
    nodes = _ids(client, "node")
    assert nodes
    for node in nodes.values():
        assert _relate(client, ups, node).status_code == 201

    for _ in range(2):
        impact = _impact(client, ups)
        assert {n for n, d in impact.items() if d["via"] == "connected_to"} == set(nodes)
        assert "immich-server" in impact  # and what runs on the nodes
        assert client.post("/api/scans").json()["status"] == "ok"
    assert not [c for c in client.get("/api/changes").json() if c["entity"]["id"] == ups]


def test_changing_and_deleting_a_device(client):
    device = _create(client)
    node = next(iter(_ids(client, "node").values()))
    _relate(client, device["id"], node)
    client.put(f"/api/entities/{device['id']}/note", json={"markdown": "Battery from 2026"})

    changed = {**UPS, "name": "nas", "device_type": "nas", "ips": ["10.0.10.8", "10.0.10.8"]}
    r = client.put(f"/api/devices/{device['id']}", json=changed).json()
    assert (r["name"], r["device_type"], r["ips"]) == ("nas", "nas", ["10.0.10.8"])
    assert len(r["relations"]) == 1
    detail = client.get(f"/api/entities/{device['id']}").json()
    assert detail["attributes"]["ips"] == ["10.0.10.8"]
    assert detail["note"] == "Battery from 2026"

    assert client.delete(f"/api/devices/{device['id']}").status_code == 200
    assert client.get(f"/api/entities/{device['id']}").status_code == 404
    assert client.delete(f"/api/devices/{device['id']}").status_code == 404
    assert "nas" not in _ids(client, "device")
    with Session(db.get_engine()) as session:
        for table in (Device, ManualRelation, Note):
            assert session.exec(select(table)).all() == []
        assert session.get(Entity, node) is not None
    assert (
        client.put(f"/api/entities/{device['id']}/note", json={"markdown": "x"}).status_code == 404
    )
    # An old tab must not reach a newer device through the id of a deleted one.
    assert _create(client)["id"] != device["id"]


def test_relations(client):
    ups = _create(client)["id"]
    switch = _create(client, name="switch-1", device_type="switch")["id"]
    out = _relate(client, switch, ups, direction="out").json()["relations"]
    assert [(r["direction"], r["entity"]["name"]) for r in out] == [("out", "ups-1")]
    assert _impact(client, ups)["switch-1"]["depth"] == 1

    assert _relate(client, switch, ups, direction="out").status_code == 422  # twice
    assert _relate(client, switch, switch).status_code == 422
    assert _relate(client, switch, 99999).status_code == 404
    assert _relate(client, switch, ups, rel="routes_to").status_code == 422
    # Only a device has relations by hand.
    node = next(iter(_ids(client, "node").values()))
    assert _relate(client, node, ups).status_code == 404

    other = _create(client, name="router")["id"]
    gone = _create(client, name="old")["id"]
    assert client.delete(f"/api/devices/{gone}").status_code == 200
    assert _relate(client, switch, gone).status_code == 404
    path = f"/relations/{out[0]['id']}"
    assert client.delete(f"/api/devices/{other}{path}").status_code == 404
    assert client.delete(f"/api/devices/{switch}{path}").json()["relations"] == []
    assert _impact(client, ups) == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "  "},
        {"name": "a" * 201},
        {"device_type": "toaster"},
        {"ips": ["ups.lan"]},
        {"links": ["javascript:alert(1)"]},
        {"links": ["http://"]},
        {"links": ["http://a b"]},
        {"links": ["https://admin:pass/word@10.0.10.9/"]},
    ],
)
def test_invalid_input_is_refused(client, changes):
    assert client.post("/api/devices", json={**UPS, **changes}).status_code == 422


def test_secrets_in_links_are_masked(client):
    links = ["https://admin:hunter2@10.0.10.9/", "https://10.0.10.9/?token=hunter2"]
    device = _create(client, links=links)
    assert "hunter2" not in str(device) and "********" in device["links"][0]
    # Saving the form again keeps them as they are.
    assert _create(client, links=device["links"])["links"] == device["links"]


def test_a_link_keeps_its_port_whatever_the_host_is_called(client):
    links = ["https://auth.example:8443/", "http://key-vault.lan:80/a?b=1", "http://[fd00::1]:80/"]
    assert _create(client, links=links)["links"] == links
    masked = _create(client, links=["https://auth.example:8443/?token=hunter2"])["links"]
    assert masked == ["https://auth.example:8443/?token=********"]


def test_a_name_is_one_line(client):
    assert _create(client, name=" ups\r rack\n1 ")["name"] == "ups rack 1"
    assert _create(client, name=f"a{' ' * 300}b")["name"] == "a b"
    assert _cell("ups\rrack\r\n1") == "ups rack 1"


def test_search_topology_csv_and_network(client):
    ups = _create(client)["id"]
    node = next(iter(_ids(client, "node").values()))
    _relate(client, ups, node)
    hits = client.get("/api/search", params={"q": "10.0.10.9"}).json()
    assert ups in [h["entity"]["id"] for h in hits]
    topology = client.get("/api/topology").json()
    assert ups in [n["id"] for n in topology["nodes"]]
    assert {"from": node, "to": ups, "type": "connected_to"} in topology["edges"]
    assert "ups-1,device,manual,,10.0.10.9" in client.get("/api/export/inventory.csv").text
    addresses = {a["ip"]: a for a in client.get("/api/network").json()["addresses"]}
    assert addresses["10.0.10.9"]["used_by"] == [{"id": ups, "name": "ups-1", "kind": "device"}]


def test_runbook_and_export_list_the_devices(client):
    ups = _create(client)["id"]
    switch = _create(client, name="switch-1", device_type="switch", ips=[], links=[])["id"]
    router = _create(client, name="router-1", device_type="router")["id"]
    _create(client, name="printer", device_type="other")
    _relate(client, switch, router, direction="out")
    with Session(db.get_engine()) as session:
        inv = Inventory(session)
        vm = next(e.id for e in inv.hosts() if e.kind == "vm" and inv.targets(e.id, "runs_on"))
        node = inv.targets(vm, "runs_on")[0]
        node_name = inv.entities[node].name
    _relate(client, ups, node)
    _relate(client, switch, node)

    book = client.get(f"/api/runbooks/{vm}").json()
    assert [(d["name"], d["needed_by"]) for d in book["devices"]] == [
        ("ups-1", node_name),
        ("switch-1", node_name),
        ("router-1", "switch-1"),
    ]
    with Session(db.get_engine()) as session:
        files = build_export(session)
        assert "manual" not in {s for b in export_runbooks(session) for s in b.get("sources", [])}
    page = files["device/ups-1.md"]
    assert "## If this goes down" in page and f"[{node_name}](../node/" in page
    assert "http://10.0.10.9" in page
    name = book["host"]["name"]
    assert "## Devices it depends on" in files[f"runbook/{name}.md"]
    assert "Devices it depends on" in files["handbook.html"]
    assert "connected to" in files["README.md"]


def test_a_runbook_lists_what_its_compose_projects_need(client):
    project = _ids(client, "compose_project")["immich"]
    nas = _create(client, name="nas", device_type="nas")["id"]
    _relate(client, nas, project, rel="depends_on")
    vm = _ids(client, "vm")["docker-01"]
    book = client.get(f"/api/runbooks/{vm}").json()
    assert [(d["name"], d["needed_by"]) for d in book["devices"]] == [("nas", "immich")]


def test_a_device_on_a_host_belongs_to_its_runbook_only_as_affected(client):
    with Session(db.get_engine()) as session:
        host = next(h.id for h in Inventory(session).hosts() if h.kind == "vm")
    app = _create(client, name="controller", device_type="other")["id"]
    _relate(client, app, host, rel="runs_on", direction="out")
    book = client.get(f"/api/runbooks/{host}").json()
    assert "controller" in [d["name"] for d in book["impact"]]
    assert book["devices"] == []


def _scanned(session, status="ok", failed=(), read=()):
    scan = Scan(status=status)
    session.add(scan)
    session.flush()
    session.add_all([ScanSource(scan_id=scan.id, source=s, status="failed") for s in failed])
    session.add_all([ScanSource(scan_id=scan.id, source=s, status="ok") for s in read])
    session.commit()
    return scan


def test_a_relation_to_a_removed_entry_is_hidden_until_it_is_back(client):
    ups = _create(client)["id"]
    with Session(db.get_engine()) as session:
        gone = Entity(source="pve", kind="node", external_id="old", name="old-node")
        session.add(gone)
        session.commit()
        gone_id = gone.id
    _relate(client, ups, gone_id)
    detail = client.get(f"/api/entities/{ups}").json()
    assert detail["related"] == [] and detail["impact"] == []
    # It can still be seen and removed on the device itself.
    assert len(client.get(f"/api/devices/{ups}").json()["relations"]) == 1

    with Session(db.get_engine()) as session:
        _scanned(session, "partial", failed=["pve"])
    detail = client.get(f"/api/entities/{ups}").json()
    assert [d["entity"]["name"] for d in detail["impact"]] == ["old-node"]


def test_an_entry_removed_before_its_source_failed_stays_hidden(client):
    ups = _create(client)["id"]
    with Session(db.get_engine()) as session:
        seen = _scanned(session, read=["pve"]).id
        ids = []
        for name, last_seen in (("removed", seen), ("unreachable", seen + 1)):
            entity = Entity(
                source="pve", kind="node", external_id=name, name=name, last_seen_scan=last_seen
            )
            session.add(entity)
            session.commit()
            ids.append(entity.id)
        assert _scanned(session, read=["pve"]).id == seen + 1
        _scanned(session, "partial", failed=["pve"])
    for i in ids:
        _relate(client, ups, i)
    detail = client.get(f"/api/entities/{ups}").json()
    assert [r["entity"]["name"] for r in detail["related"]] == ["unreachable"]


def test_a_kept_runbook_has_the_devices_of_today(client):
    old = _create(client, name="ups-old")["id"]
    with Session(db.get_engine()) as session:
        inv = Inventory(session)
        vm = next(e for e in inv.hosts() if e.kind == "vm" and inv.targets(e.id, "runs_on"))
        vm_id, source, node = vm.id, vm.source, inv.targets(vm.id, "runs_on")[0]
    _relate(client, old, node)
    assert client.post("/api/scans").json()["status"] == "ok"
    with Session(db.get_engine()) as session:
        _scanned(session, "partial", failed=[source])

    def kept():
        with Session(db.get_engine()) as session:
            book = next(b for b in export_runbooks(session) if b["host"]["id"] == vm_id)
        assert book["kept_from"] and book["steps"]
        return book

    assert [d["name"] for d in kept()["devices"]] == ["ups-old"]
    client.delete(f"/api/devices/{old}")
    new = _create(client, name="ups-new")["id"]
    _relate(client, new, node)
    app = _create(client, name="controller", device_type="other")["id"]
    _relate(client, app, vm_id, rel="runs_on", direction="out")
    book = kept()
    assert [d["name"] for d in book["devices"]] == ["ups-new"]
    assert {"controller", "immich-server"} <= {d["name"] for d in book["impact"]}


def test_a_deleted_device_leaves_the_export_even_after_a_partial_scan(tmp_path):
    write_export({"device/ups.md": "x", "vm/a.md": "x"}, tmp_path)
    write_export({"README.md": "x"}, tmp_path, remove_stale=False)
    assert not (tmp_path / "device/ups.md").exists()
    assert (tmp_path / "vm/a.md").exists()


def test_devices_work_before_the_first_scan(session):
    entity = Entity(source="manual", kind="device", external_id="a", name="router")
    session.add(entity)
    session.flush()
    session.add(Device(entity_id=entity.id, device_type="router", ips=["10.0.10.1"]))
    session.commit()
    inv = Inventory(session)
    assert [e.name for e in inv.by_kind_and_name()] == ["router"]
    assert inv.attrs(entity.id)["device_type"] == "router"
    assert build_export(session) == {}
    network = network_overview(session)
    assert [a["ip"] for a in network["addresses"]] == ["10.0.10.1"]
    assert (network["incomplete"], network["errors"]) == (False, [])


def test_runbook_without_devices_is_unchanged(client):
    with Session(db.get_engine()) as session:
        inv = Inventory(session)
        assert all(build_runbook(inv, h, [])["devices"] == [] for h in inv.hosts())
