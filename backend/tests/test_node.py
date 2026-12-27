"""Storage and network of a Proxmox node (#89)."""

from app.collectors.proxmox import ProxmoxCollector
from app.collectors.proxmox_node import interface_rows, storage_rows
from app.config import SourceConfig
from app.core.analysis.diff import attributes_hash, diff_attributes
from app.core.analysis.guest import guest_needs, guest_tables, keep_needs
from tests.test_proxmox import _Endpoint

GB = 2**30
ROUTES = {
    "nodes": [{"node": "pve", "status": "online"}],
    "nodes/pve/qemu": [],
    "nodes/pve/lxc": [],
    "storage": [
        {"storage": "tank", "type": "zfspool", "pool": "rpool/data"},
        {"storage": "nas", "type": "nfs", "server": "10.0.10.30", "export": "/srv/vm"},
        {"storage": "local-lvm", "type": "lvmthin", "vgname": "pve", "thinpool": "data"},
    ],
    "nodes/pve/storage": [
        {
            "storage": "tank",
            "type": "zfspool",
            "content": "rootdir,images",
            "active": 1,
            "shared": 0,
            "used": 10 * GB,
            "total": 100 * GB,
        },
        {"storage": "nas", "type": "nfs", "content": "backup", "active": 0, "shared": 1},
        {"storage": "local-lvm", "type": "lvmthin", "content": "images", "active": 1},
    ],
    "nodes/pve/disks/zfs": [
        {"name": "rpool", "health": "ONLINE", "size": 200 * GB, "alloc": 20 * GB}
    ],
    "nodes/pve/disks/list": [
        {
            "devpath": "/dev/sda",
            "model": "Example SSD",
            "serial": "unknown",
            "type": "ssd",
            "size": 256 * GB,
            "used": "ZFS",
        }
    ],
    "nodes/pve/network": [
        {"iface": "eno1", "type": "eth", "method": "manual"},
        {
            "iface": "vmbr0",
            "type": "bridge",
            "cidr": "10.0.10.5/24",
            "address": "10.0.10.5",
            "gateway": "10.0.10.1",
            "bridge_ports": "eno1",
            "bridge_vlan_aware": 1,
            "comments": "uplink password=hunter2\n",
        },
        {"iface": "eno1.20", "type": "vlan", "method": "manual"},
    ],
}


def collect(routes):
    collector = ProxmoxCollector()
    collector._api = lambda source: _Endpoint(routes)
    source = SourceConfig(name="pve", type="proxmox", options={})
    return collector.collect(source).entities[0].attributes


def test_node_storage_and_network():
    a = collect(ROUTES)
    storage, network = a["node_storage"], a["node_network"]
    assert {s["name"]: s["location"] for s in storage["storages"]} == {
        "local-lvm": "pve/data",
        "nas": "10.0.10.30:/srv/vm",
        "tank": "rpool/data",
    }
    tank = storage["storages"][-1]
    assert (tank["used_gb"], tank["total_gb"], tank["content"]) == (10, 100, "images, rootdir")
    assert storage["storages"][1]["active"] is False
    assert storage["zfs_pools"][0]["status"] == "ONLINE"
    assert storage["disks"][0]["serial"] is None
    assert "unreadable" not in storage

    vlan, bridge = network["interfaces"]  # eno1 is only named as the bridge's port
    assert (vlan["name"], vlan["attached_to"], vlan["vlan"]) == ("eno1.20", "eno1", "20")
    assert bridge["addresses"] == ["10.0.10.5/24"] and bridge["vlan_aware"]
    assert "hunter2" not in str(a)


def test_unreadable_parts_are_named_and_do_not_stop_the_scan():
    denied = PermissionError("403 Permission check failed")
    a = collect({**ROUTES, "nodes/pve/disks/zfs": denied, "nodes/pve/network": denied})
    assert a["node_storage"]["zfs_pools"] is None
    assert a["node_storage"]["unreadable"] == ["zfs_pools"]
    assert a["node_storage"]["storages"]
    assert a["node_network"] == {"interfaces": None, "unreadable": ["interfaces"]}


def test_disks_are_listed_without_smart():
    seen = {}

    class Recorder(_Endpoint):
        def __getattr__(self, name):
            return Recorder(self.routes, (*self.path, name))

        def __call__(self, *parts):
            return Recorder(self.routes, (*self.path, *map(str, parts)))

        def get(self, **params):
            seen["/".join(self.path)] = params
            return super().get(**params)

    ProxmoxCollector._node_details(Recorder(ROUTES)("nodes", "pve"), [])
    assert seen["nodes/pve/disks/list"] == {"skipsmart": 1}


def test_usage_is_not_a_change_but_a_degraded_pool_is():
    old = collect(ROUTES)
    fuller = {**ROUTES["nodes/pve/storage"][0], "used": 50 * GB, "total": 99 * GB}
    new = collect({**ROUTES, "nodes/pve/storage": [fuller, *ROUTES["nodes/pve/storage"][1:]]})
    assert old != new
    assert attributes_hash(old) == attributes_hash(new)
    assert diff_attributes(old, new) == {}

    pool = {**ROUTES["nodes/pve/disks/zfs"][0], "health": "DEGRADED", "alloc": 30 * GB}
    new = collect({**ROUTES, "nodes/pve/disks/zfs": [pool]})
    assert attributes_hash(old) != attributes_hash(new)
    assert diff_attributes(old, new) == {
        "node_storage.zfs_pools[rpool].status": {"old": "ONLINE", "new": "DEGRADED"}
    }


def test_location_never_shows_credentials():
    rows = storage_rows(
        [{"storage": "x", "type": "dir"}],
        [{"storage": "x", "type": "dir", "path": "smb://user:hunter2@nas/share"}],
    )
    assert "hunter2" not in rows[0]["location"]


def test_guest_needs_only_what_it_uses():
    node = collect(ROUTES)
    guest = {
        "disks": [{"storage": "tank"}, {"storage": None}],
        "network": {"net0": "virtio=AA:BB:CC:00:00:01,bridge=vmbr0,tag=10"},
    }
    needs = guest_needs(guest, node)
    assert [s["name"] for s in needs["storages"]] == ["tank"]
    assert [b["name"] for b in needs["bridges"]] == ["vmbr0"]
    titles = [title for title, _ in guest_tables({"needs": needs, "backup_jobs": []})]
    assert titles[:2] == ["Storage it needs on the node", "Bridges it needs on the node"]
    older_scan = guest_needs(guest, {})
    assert older_scan == {"storages": [], "bridges": [], "unreadable": []}


def test_interfaces_with_an_address_of_their_own_are_kept():
    rows = interface_rows(
        [
            {"iface": "eno2", "type": "eth", "address": "10.0.30.5"},
            {"iface": "bond0", "type": "bond", "slaves": "eno3 eno4", "bond_mode": "802.3ad"},
        ]
    )
    assert [r["name"] for r in rows] == ["bond0", "eno2"]
    assert rows[0]["attached_to"] == "eno3 eno4"


def test_missing_storage_definitions_are_named():
    a = collect({**ROUTES, "storage": PermissionError("403 Permission check failed")})
    assert a["node_storage"]["storages"][0]["location"] is None
    assert a["node_storage"]["unreadable"] == ["locations"]


def test_a_setting_named_like_a_reading_is_still_a_change():
    old, new = ({"config": {"env": {"total_gb": v}}} for v in ("10", "20"))
    assert attributes_hash(old) != attributes_hash(new)
    assert diff_attributes(old, new) == {"config.env.total_gb": {"old": "10", "new": "20"}}


def test_unreadable_needs_are_kept_from_the_earlier_runbook():
    guest = {"disks": [{"storage": "tank"}], "network": {"net0": "virtio=AA,bridge=vmbr0"}}
    denied = PermissionError("403 Permission check failed")
    complete = guest_needs(guest, collect(ROUTES))
    routes = {**ROUTES, "nodes/pve/storage": denied, "nodes/pve/network": denied}
    needs = guest_needs(guest, collect(routes))
    assert needs == {"storages": [], "bridges": [], "unreadable": ["storages", "bridges"]}
    tables = dict(guest_tables({"needs": needs, "backup_jobs": []}))
    assert "could not read" in str(tables["Storage it needs on the node"])

    keep_needs(needs, {**complete, "bridges": []})
    assert needs["storages"] == complete["storages"] and needs["kept"] == ["storages"]
    titles = [title for title, _ in guest_tables({"needs": needs, "backup_jobs": []})]
    assert "from an earlier scan" in titles[0] and "earlier" not in titles[1]


def test_unreadable_locations_are_kept_or_named():
    guest = {"disks": [{"storage": "tank"}], "network": {}}
    complete = guest_needs(guest, collect(ROUTES))
    denied = collect({**ROUTES, "storage": PermissionError("403 Permission check failed")})
    needs = guest_needs(guest, denied)
    assert needs["storages"][0]["location"] is None and needs["unreadable"] == ["locations"]

    def title(needs):
        return guest_tables({"needs": needs, "backup_jobs": []})[0][0]

    assert "could not read the locations" in title(needs)
    keep_needs(needs, complete)
    assert needs["storages"][0]["location"] == "rpool/data" and needs["kept"] == ["locations"]
    assert "(locations from an earlier scan" in title(needs)

    needs["storages"].append({"name": "new", "location": None})
    assert "(some locations from an earlier scan" in title(needs)
