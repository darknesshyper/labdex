"""In which order to rebuild several machines (#230)."""

import pytest
from homelab import Homelab
from sqlmodel import Session

from app import db
from app.core.analysis.rebuild_order import rebuild_order
from app.core.analysis.runbook import (
    all_runbooks,
    export_runbooks,
    refresh_runbook_snapshots,
)
from app.core.output.export import build_export
from app.models import Relation, Scan, ScanSource


def _link(session, lab, source, target, kind):
    session.add(Relation(scan_id=lab.scan.id, from_id=source.id, to_id=target.id, type=kind))
    session.flush()


def _order(session):
    return rebuild_order(all_runbooks(session))


def _names(session):
    return [item["name"] for item in _order(session)]


@pytest.fixture
def lab(session):
    return Homelab(session)


def test_demo_starts_with_node_dns_and_proxy(client):
    order = client.get("/api/rebuild-order").json()
    assert [(i["name"], i["roles"]) for i in order] == [
        ("pve1", ["node"]),
        ("adguard", ["dns"]),
        ("docker-01", ["proxy"]),
        ("nas-backup", []),
    ]
    assert [i["runbook"] for i in order] == [False, True, True, True]
    docker = order[2]
    # Its guest runs on the node, and its name comes from the DNS server.
    assert [n["name"] for n in docker["needs"]] == ["pve1", "adguard"]


def test_what_a_host_needs_comes_first(session, lab):
    node = lab.add("node", "pve1")
    dns = lab.add("lxc", "zz-dns", node)
    lab.add("dns_server", "dns", dns)
    nas = lab.add("vm", "zz-nas", node)
    apps = lab.add("vm", "apps", node)
    docker = lab.add("docker_host", "apps", apps)
    app = lab.add("container", "app", docker)
    _link(session, lab, app, nas, "depends_on")
    assert _names(session) == ["pve1", "zz-dns", "zz-nas", "apps"]


def test_a_dns_server_waits_for_what_it_needs(session, lab):
    nas = lab.add("vm", "nas")
    dns = lab.add("vm", "dns")
    lab.add("dns_server", "pihole", dns, source="pihole")
    _link(session, lab, dns, nas, "depends_on")
    # The record of the NAS on that server does not turn the order around.
    record = lab.add("dns_record", "nas.lan", source="pihole")
    _link(session, lab, record, nas, "resolves_to")
    lab.add("vm", "apps")
    order = _order(session)
    assert [i["name"] for i in order] == ["nas", "dns", "apps"]
    assert order[0]["needs"] == []  # the DNS server comes later, so it cannot wait for it


def test_cycles_do_not_break_the_order(session, lab):
    dns = lab.add("vm", "zz-dns")
    lab.add("dns_server", "pihole", dns)
    a, b = lab.add("vm", "a"), lab.add("vm", "b")
    for source, target in ((a, b), (b, a), (b, dns), (dns, a)):
        _link(session, lab, source, target, "depends_on")
    assert _names(session) == ["zz-dns", "a", "b"]


def test_needs_reach_through_devices_and_nodes(session, lab):
    storage_node, node = lab.add("node", "pve1"), lab.add("node", "pve2")
    nas = lab.add("vm", "zz-nas", storage_node)
    switch = lab.add("device", "switch")
    web = lab.add("vm", "web", node)
    _link(session, lab, node, switch, "connected_to")
    _link(session, lab, switch, nas, "depends_on")
    order = _order(session)
    assert [i["name"] for i in order] == ["pve1", "pve2", "zz-nas", "web"]
    assert [n["name"] for n in order[3]["needs"]] == ["pve2", "zz-nas"]
    assert web.id == order[3]["id"]


def test_a_compose_project_belongs_to_its_host(session, lab):
    db_host, web_host = lab.add("docker_host", "zz-db"), lab.add("docker_host", "web")
    database = lab.add("container", "db", db_host)
    project = lab.add("compose_project", "db")
    _link(session, lab, database, project, "member_of")
    web = lab.add("container", "web", web_host)
    _link(session, lab, web, project, "depends_on")
    assert _names(session) == ["zz-db", "web"]


def test_a_node_read_over_ssh_is_listed_once(session, lab):
    node = lab.add("node", "pve1")
    host = lab.add("linux_host", "pve1")
    lab.add("vm", "apps", node)
    order = _order(session)
    assert [(i["id"], i["roles"]) for i in order] == [(host.id, ["node"]), (order[1]["id"], [])]
    assert [n["id"] for n in order[1]["needs"]] == [host.id]


@pytest.mark.parametrize(
    ("image", "roles"),
    [
        ("traefik:v3.2", ["proxy"]),
        ("docker.io/library/caddy@sha256:1", ["proxy"]),
        ("jc21/nginx-proxy-manager:2", ["proxy"]),
        ("pihole/pihole:latest", ["dns"]),
        ("adguard/adguardhome", ["dns"]),
        ("nginx:1", []),
    ],
)
def test_roles_from_the_image(session, lab, image, roles):
    host = lab.add("docker_host", "host")
    lab.add("container", "c", host, image={"reference": image})
    assert _order(session)[0]["roles"] == roles


def test_only_the_proxy_that_serves_the_domains(session, lab):
    proxy, apps = lab.add("docker_host", "zz-proxy"), lab.add("docker_host", "apps")
    lab.add("container", "traefik", proxy, image={"reference": "traefik:v3"})
    # Caddy is a web server here, no domain goes through it.
    site = lab.add("container", "site", apps, image={"reference": "caddy:2"})
    domain = lab.add("domain", "www.home.example", proxy={"type": "traefik"})
    _link(session, lab, domain, site, "routes_to")
    order = _order(session)
    assert [(i["name"], i["roles"]) for i in order] == [("zz-proxy", ["proxy"]), ("apps", [])]
    assert [n["name"] for n in order[1]["needs"]] == ["zz-proxy"]


def test_systemd_services_count_too(session, lab):
    host = lab.add("linux_host", "host")
    lab.add("service", "caddy", host, unit={"name": "caddy.service"})
    lab.add("service", "dns", host, unit={"name": "AdGuardHome.service"})
    assert _order(session)[0]["roles"] == ["dns", "proxy"]


def test_the_order_survives_when_proxmox_is_down(session, lab):
    """The moment it is needed: the latest scan has no node and no guests any more."""
    node = lab.add("node", "pve1", source="pve")
    dns = lab.add("lxc", "zz-dns", node, source="pve")
    lab.add("dns_server", "pihole", dns, source="pve")
    lab.add("vm", "apps", node, source="pve")
    refresh_runbook_snapshots(session)
    scan = Scan(status="partial", errors=["pve: timed out"])
    session.add(scan)
    session.flush()
    session.add(ScanSource(scan_id=scan.id, source="pve", status="failed"))
    session.commit()
    order = rebuild_order(export_runbooks(session))
    assert [i["name"] for i in order] == ["pve1", "zz-dns", "apps"]


def test_a_runbook_kept_by_an_older_version_still_has_a_place():
    host = {"id": 1, "name": "old", "kind": "vm"}
    assert rebuild_order([{"host": host}]) == [{**host, "roles": [], "needs": [], "runbook": True}]
    assert rebuild_order([]) == []


def test_export_and_handbook_show_the_order(client):
    with Session(db.get_engine()) as session:
        files = build_export(session)
    readme = files["README.md"].split("## Rebuild runbooks", 1)[1]
    assert "1. [pve1](" in readme and "Proxmox node" in readme
    assert "2. [adguard](runbook/adguard.md) (DNS server; needs pve1)" in readme
    assert "3. [docker-01](runbook/docker-01.md) (reverse proxy; needs pve1, adguard)" in readme
    handbook = files["handbook.html"]
    toc = handbook[handbook.index("<nav") : handbook.index("</nav>")]
    assert "DNS server; needs pve1" in toc
    for text in (toc, handbook[handbook.index("</nav>") :]):  # the sections follow the list
        assert text.index("adguard") < text.index("docker-01") < text.index("nas-backup")
