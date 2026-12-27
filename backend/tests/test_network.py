"""#86: IP and port overview with conflicts."""

from types import SimpleNamespace

from app.core.analysis.network import build_network


def ent(eid, kind, name):
    return SimpleNamespace(id=eid, kind=kind, name=name)


def test_ip_owners_named_by_and_conflicts():
    entities = {
        1: ent(1, "vm", "docker-01"),
        2: ent(2, "docker_host", "docker-01"),
        3: ent(3, "lxc", "adguard"),
        4: ent(4, "vm", "old-vm"),
        5: ent(5, "dns_record", "docker-01.lan"),
        6: ent(6, "dhcp_lease", "docker-01"),
    }
    attrs = {
        1: {"ips": ["10.0.0.21"]},
        2: {"address": "10.0.0.21"},
        3: {"ips": ["10.0.0.2"]},
        4: {"ips": ["10.0.0.2"]},
        5: {"dns": {"answers": ["10.0.0.21", "other.lan"]}},
        6: {"dhcp": {"ip": "10.0.0.21"}},
    }
    net = build_network(entities, attrs, [(2, 1, "runs_on")])
    by_ip = {a["ip"]: a for a in net["addresses"]}
    # Docker host inside its VM is one machine, not a conflict.
    assert not by_ip["10.0.0.21"]["conflict"]
    assert {n["via"] for n in by_ip["10.0.0.21"]["named_by"]} == {"dns", "dhcp"}
    assert by_ip["10.0.0.2"]["conflict"]
    assert [c["ip"] for c in net["conflicts"] if c["type"] == "ip"] == ["10.0.0.2"]


def test_a_host_on_a_device_shares_its_address():
    """A NAS entered by hand whose Docker is read by Labdex is one machine (#98)."""
    entities = {1: ent(1, "device", "nas"), 2: ent(2, "docker_host", "nas-docker")}
    attrs = {1: {"ips": ["10.0.0.5"]}, 2: {"address": "10.0.0.5"}}
    assert build_network(entities, attrs, [])["conflicts"]
    net = build_network(entities, attrs, [(2, 1, "runs_on")])
    assert net["conflicts"] == []
    assert [e["name"] for e in net["addresses"][0]["used_by"]] == ["nas", "nas-docker"]


def test_port_conflicts_ignore_docker_proxy():
    entities = {
        1: ent(1, "vm", "docker-01"),
        2: ent(2, "docker_host", "docker-01"),
        3: ent(3, "linux_host", "docker-01"),
        4: ent(4, "container", "traefik"),
        5: ent(5, "container", "web"),
    }
    attrs = {
        1: {},
        2: {},
        3: {
            "listening_ports": [
                {"address": "0.0.0.0", "port": 443, "process": "docker-proxy"},
                {"address": "127.0.0.1", "port": 8080, "process": "nginx"},
                {"address": "0.0.0.0", "port": 22, "process": "sshd"},
            ]
        },
        4: {"network": {"ports": ["0.0.0.0:443->443/tcp"]}},
        5: {"network": {"ports": ["0.0.0.0:8080->80/tcp"]}},
    }
    rels = [(2, 1, "runs_on"), (3, 1, "runs_on"), (4, 2, "runs_on"), (5, 2, "runs_on")]
    net = build_network(entities, attrs, rels)
    assert [p["machine"]["name"] for p in net["ports"]] == ["docker-01"]
    clashes = [c for c in net["conflicts"] if c["type"] == "port"]
    # nginx vs. the web container; 443 is docker-proxy
    assert [c["port"] for c in clashes] == [8080]
    rows = {(p["port"], p["by"].get("process")): p for p in net["ports"][0]["ports"]}
    assert not rows[(443, "docker-proxy")]["conflict"]


def test_port_conflict_lists_only_overlapping_owners():
    entities = {1: ent(1, "linux_host", "web-01")}
    attrs = {
        1: {
            "listening_ports": [
                {"address": "10.0.0.1", "port": 8080, "process": "nginx"},
                {"address": "10.0.0.1", "port": 8080, "process": "nginx"},
                {"address": "10.0.0.1", "port": 8080, "process": "apache2"},
                {"address": "10.0.0.2", "port": 8080, "process": "other"},
            ]
        }
    }
    net = build_network(entities, attrs, [])
    (clash,) = [c for c in net["conflicts"] if c["type"] == "port"]
    assert sorted(e["process"] for e in clash["entities"]) == ["apache2", "nginx"]
    flagged = {p["by"]["process"] for p in net["ports"][0]["ports"] if p["conflict"]}
    assert flagged == {"apache2", "nginx"}


def test_api(client):
    client.post("/api/scans", headers={"X-Labdex-CSRF": "1"})
    net = client.get("/api/network").json()
    assert net["addresses"] and net["ports"]


def test_port_overlap_respects_address_families():
    entities = {1: ent(1, "linux_host", "web-01")}
    attrs = {
        1: {
            "listening_ports": [
                {"address": "0.0.0.0", "port": 8080, "process": "a"},
                {"address": "::1", "port": 8080, "process": "b"},
                {"address": "0.0.0.0", "port": 9090, "process": "c"},
                {"address": "10.0.0.1", "port": 9090, "process": "d"},
                {"address": "::", "port": 7070, "process": "e"},
                {"address": "10.0.0.1", "port": 7070, "process": "f"},
            ]
        }
    }
    net = build_network(entities, attrs, [])
    assert sorted(c["port"] for c in net["conflicts"]) == [7070, 9090]


def test_every_overlapping_row_is_marked():
    entities = {1: ent(1, "linux_host", "web-01")}
    attrs = {
        1: {
            "listening_ports": [
                {"address": "10.0.0.1", "port": 80, "process": "nginx"},
                {"address": "10.0.0.1", "port": 80, "process": "nginx"},
                {"address": "10.0.0.1", "port": 80, "process": "apache2"},
            ]
        }
    }
    net = build_network(entities, attrs, [])
    assert all(p["conflict"] for p in net["ports"][0]["ports"])


def test_network_md_escapes_and_warns_when_incomplete():
    from app.core.output.export.render import _network_md

    net = {
        "incomplete": True,
        "errors": ["proxmox: timeout"],
        "conflicts": [],
        "addresses": [
            {
                "ip": "10.0.0.1",
                "conflict": False,
                "used_by": [{"id": 1, "name": "a|b"}],
                "named_by": [],
            }
        ],
        "ports": [
            {
                "machine": {"id": 1, "name": "a|b"},
                "ports": [
                    {
                        "port": 80,
                        "proto": "tcp",
                        "address": "",
                        "conflict": False,
                        "by": {"id": 1, "name": "a|b", "process": "web|worker"},
                    }
                ],
            }
        ],
    }
    md = _network_md(net, {1: "vm/a.md"})
    assert "**Incomplete:**" in md and "proxmox: timeout" in md
    row = next(line for line in md.splitlines() if line.startswith("| `80/tcp`"))
    assert row.count(" | ") == 2  # still three columns
    assert "web\\|worker" in row
