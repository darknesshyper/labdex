from app.collectors.base import CollectedEntity
from app.collectors.proxmox import (
    ProxmoxCollector,
    agent_enabled,
    clean_ip,
    ips_from_agent,
    ips_from_config,
    ips_from_lxc_interfaces,
)
from app.config import SourceConfig
from app.core.scan.matcher import match

AGENT = {
    "result": [
        {"name": "lo", "ip-addresses": [{"ip-address": "127.0.0.1", "prefix": 8}]},
        {
            "name": "eth0",
            "ip-addresses": [
                {"ip-address": "10.0.10.21", "prefix": 24},
                {"ip-address": "fe80::1", "prefix": 64},
                {"ip-address": "fd00::21", "prefix": 64},
            ],
        },
        {"name": "docker0", "ip-addresses": [{"ip-address": "172.17.0.1", "prefix": 16}]},
        {"name": "br-1a2b3c4d5e6f", "ip-addresses": [{"ip-address": "172.18.0.1", "prefix": 16}]},
    ]
}


def test_clean_ip():
    assert clean_ip("192.168.1.5/24") == "192.168.1.5"
    assert clean_ip("127.0.0.1") is None
    assert clean_ip("fe80::1/64") is None
    assert clean_ip("dhcp") is None


def test_ips_from_agent_skips_loopback_link_local_and_docker_bridges():
    assert ips_from_agent(AGENT) == ["10.0.10.21", "fd00::21"]


def test_ips_from_lxc_interfaces():
    data = [
        {"name": "lo", "inet": "127.0.0.1/8"},
        {"name": "eth0", "inet": "10.0.10.2/24", "inet6": "fe80::2/64 fd00::2/64"},
    ]
    assert ips_from_lxc_interfaces(data) == ["10.0.10.2", "fd00::2"]


def test_ips_from_config():
    config = {
        "net0": "name=eth0,bridge=vmbr0,ip=10.0.10.2/24,gw=10.0.10.1,ip6=dhcp",
        "ipconfig0": "ip=10.0.10.30/24,gw=10.0.10.1",
        "net1": "virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr1",
        "description": "ip=1.2.3.4",
    }
    assert ips_from_config(config) == ["10.0.10.2", "10.0.10.30"]


def test_agent_enabled():
    assert agent_enabled({"agent": "1"})
    assert agent_enabled({"agent": "enabled=1,fstrim_cloned_disks=1"})
    assert not agent_enabled({"agent": "0"})
    assert not agent_enabled({})


class _Endpoint:
    """Tiny stand-in for proxmoxer: attribute and call access build a path, get() looks it up."""

    def __init__(self, routes, path=()):
        self.routes, self.path = routes, path

    def __getattr__(self, name):
        return _Endpoint(self.routes, (*self.path, name))

    def __call__(self, *parts):
        return _Endpoint(self.routes, (*self.path, *map(str, parts)))

    def get(self, **params):
        value = self.routes["/".join(self.path)]
        if isinstance(value, Exception):
            raise value
        return value


def test_collect_reads_ips_and_falls_back_to_config():
    routes = {
        "nodes": [{"node": "pve", "status": "online"}],
        "nodes/pve/qemu": [
            {"vmid": 101, "name": "docker-01", "status": "running"},
            {"vmid": 103, "name": "no-agent", "status": "running"},
            {"vmid": 104, "name": "stopped", "status": "stopped"},
        ],
        "nodes/pve/qemu/101/config": {"agent": "1"},
        "nodes/pve/qemu/101/agent/network-get-interfaces": AGENT,
        "nodes/pve/qemu/103/config": {"agent": "1", "ipconfig0": "ip=10.0.10.33/24"},
        "nodes/pve/qemu/103/agent/network-get-interfaces": RuntimeError("403 Forbidden"),
        "nodes/pve/qemu/104/config": {"ipconfig0": "ip=10.0.10.34/24"},
        "nodes/pve/lxc": [{"vmid": 102, "name": "adguard", "status": "running"}],
        "nodes/pve/lxc/102/config": {"net0": "name=eth0,ip=dhcp"},
        "nodes/pve/lxc/102/interfaces": [{"name": "eth0", "inet": "10.0.10.2/24"}],
    }
    collector = ProxmoxCollector()
    collector._api = lambda source: _Endpoint(routes)
    result = collector.collect(SourceConfig(name="pve", type="proxmox", options={}))
    by_id = {(e.kind, e.external_id): e.attributes for e in result.entities}

    assert by_id[("vm", "101")]["ips"] == ["10.0.10.21", "fd00::21"]
    assert by_id[("vm", "101")]["ips_source"] == "guest_agent"
    assert by_id[("vm", "103")]["ips"] == ["10.0.10.33"]
    assert by_id[("vm", "103")]["ips_source"] == "config"
    assert "403" in by_id[("vm", "103")]["ips_error"]
    assert by_id[("vm", "104")]["ips_source"] == "config"
    assert "ips_error" not in by_id[("vm", "104")]
    assert by_id[("lxc", "102")]["ips"] == ["10.0.10.2"]
    assert by_id[("lxc", "102")]["ips_source"] == "lxc_interfaces"


def test_matcher_ignores_addresses_shared_by_two_guests():
    entities = [
        (
            "pve",
            CollectedEntity(kind="vm", external_id="1", name="a", attributes={"ips": ["10.0.0.5"]}),
        ),
        (
            "pve",
            CollectedEntity(kind="vm", external_id="2", name="b", attributes={"ips": ["10.0.0.5"]}),
        ),
        (
            "pve",
            CollectedEntity(kind="vm", external_id="3", name="c", attributes={"ips": ["10.0.0.7"]}),
        ),
        (
            "d1",
            CollectedEntity(
                kind="docker_host", external_id="d1", name="x", attributes={"address": "10.0.0.5"}
            ),
        ),
        (
            "d2",
            CollectedEntity(
                kind="docker_host", external_id="d2", name="y", attributes={"address": "10.0.0.7"}
            ),
        ),
    ]
    links = match(entities)
    assert links == [(("d2", "docker_host", "d2"), ("pve", "vm", "3"), "runs_on")]


def test_matcher_compares_ipv6_in_canonical_form():
    entities = [
        (
            "pve",
            CollectedEntity(kind="vm", external_id="1", name="a", attributes={"ips": ["fd00::21"]}),
        ),
        (
            "h",
            CollectedEntity(
                kind="linux_host",
                external_id="h",
                name="x",
                attributes={"address": "fd00:0:0:0::21"},
            ),
        ),
    ]
    assert match(entities) == [(("h", "linux_host", "h"), ("pve", "vm", "1"), "runs_on")]


def test_collect_reads_guest_details_backup_jobs_and_snapshots():
    routes = {
        "nodes": [{"node": "pve", "status": "online"}],
        "cluster/backup": [{"id": "nightly", "vmid": "101", "storage": "pbs", "schedule": "02:00"}],
        "nodes/pve/qemu": [{"vmid": 101, "name": "docker-01", "status": "stopped"}],
        "nodes/pve/qemu/101/config": {
            "scsi0": "local-lvm:vm-101-disk-0,size=32G",
            "net0": "virtio=AA:BB:CC:00:00:01,bridge=vmbr0",
            "cipassword": "secret-hash",
        },
        "nodes/pve/qemu/101/snapshot": [
            {"name": "before-upgrade", "snaptime": 1760000000},
            {"name": "current"},
        ],
        "nodes/pve/lxc": [],
    }
    collector = ProxmoxCollector()
    collector._api = lambda source: _Endpoint(routes)
    vm = collector.collect(SourceConfig(name="pve", type="proxmox", options={})).entities[1]
    a = vm.attributes
    assert a["guest"]["disks"][0]["size_gb"] == 32
    assert a["backup_jobs"][0]["storage"] == "pbs"
    assert [s["name"] for s in a["snapshots"]] == ["before-upgrade"]
    assert "secret-hash" not in str(a)


def test_unreadable_backup_jobs_stay_unknown_and_snapshot_notes_are_masked():
    routes = {
        "nodes": [{"node": "pve", "status": "online"}],
        "cluster/backup": PermissionError("403 Permission check failed"),
        "nodes/pve/qemu": [{"vmid": 101, "name": "docker-01", "status": "stopped"}],
        "nodes/pve/qemu/101/config": {},
        "nodes/pve/qemu/101/snapshot": [
            {"name": "pre", "snaptime": 1, "description": "db password=hunter2"},
        ],
        "nodes/pve/lxc": [],
    }
    collector = ProxmoxCollector()
    collector._api = lambda source: _Endpoint(routes)
    a = (
        collector.collect(SourceConfig(name="pve", type="proxmox", options={}))
        .entities[1]
        .attributes
    )
    assert a["backup_jobs"] is None  # unknown, not "no backup"
    assert "hunter2" not in a["snapshots"][0]["description"]


def test_offline_node_does_not_fail_the_cluster():
    routes = {
        "nodes": [
            {"node": "pve-01", "status": "online"},
            {"node": "pve-02", "status": "offline"},
        ],
        "nodes/pve-01/qemu": [{"vmid": 101, "name": "docker-01", "status": "running"}],
        "nodes/pve-01/qemu/101/config": {"cores": 4},
        "nodes/pve-01/lxc": [],
        # Nothing under nodes/pve-02: asking for it would raise, as a real cluster does.
        "cluster/resources": [
            {"type": "qemu", "vmid": 101, "node": "pve-01", "status": "running"},
            {"type": "qemu", "vmid": 201, "node": "pve-02", "status": "unknown", "name": "media"},
            {"type": "lxc", "vmid": 202, "node": "pve-02"},
        ],
    }
    collector = ProxmoxCollector()
    collector._api = lambda source: _Endpoint(routes)
    result = collector.collect(SourceConfig(name="pve", type="proxmox", options={}))

    assert [(e.kind, e.external_id, e.name, e.unread) for e in result.entities] == [
        ("node", "pve-01", "pve-01", False),
        ("vm", "101", "docker-01", False),
        ("node", "pve-02", "pve-02", True),
        ("vm", "201", "media", True),
        ("lxc", "202", "", True),
    ]
    assert result.entities[2].attributes == {"status": "offline"}
    assert result.entities[3].attributes == {"vmid": 201, "status": "unknown"}
    assert result.entities[4].attributes == {"vmid": 202}  # no status: the last one stays
    off = [(r.from_key, r.to_key) for r in result.relations][1:]
    assert off == [(("vm", "201"), ("node", "pve-02")), (("lxc", "202"), ("node", "pve-02"))]
