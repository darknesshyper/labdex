"""Storage and network of a Proxmox node: what must exist before its guests can be rebuilt (#89).

Turns the answers of the Proxmox API into short rows with the same keys in every row. How full
a storage is changes with every scan, so those numbers use keys that the change history ignores
(`VOLATILE_KEYS` in app.core.diff).
"""

from __future__ import annotations

import re
from typing import Any

from app.core.masking import mask_text

GIB = 2**30


def _gb(value: Any) -> float | None:
    try:
        return round(int(value) / GIB, 1)
    except (TypeError, ValueError):
        return None


def _flag(value: Any) -> bool:
    return value in (1, "1", True)


def _location(d: dict[str, Any]) -> str | None:
    """Where a storage lives, from its definition in `/storage`: a path, pool or server."""
    kind, server = d.get("type"), d.get("server")
    if kind in ("nfs", "cifs", "pbs", "glusterfs", "cephfs", "esxi") and server:
        rest = d.get("export") or d.get("share") or d.get("datastore") or d.get("volume")
        text = f"{server}:{rest}" if rest else str(server)
    elif kind == "lvmthin":
        text = "/".join(str(v) for v in (d.get("vgname"), d.get("thinpool")) if v)
    elif kind in ("iscsi", "iscsidirect"):
        text = " ".join(str(v) for v in (d.get("portal"), d.get("target")) if v)
    else:
        text = str(d.get("path") or d.get("pool") or d.get("vgname") or d.get("monhost") or "")
    return mask_text(text) or None


def storage_rows(
    storages: list[dict[str, Any]], definitions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """`/nodes/{node}/storage` plus the cluster-wide definitions from `/storage`."""
    defined = {d.get("storage"): d for d in definitions}
    return [
        {
            "name": s["storage"],
            "kind": s.get("type"),
            "location": _location({**s, **defined.get(s["storage"], {})}),
            "content": ", ".join(sorted(filter(None, str(s.get("content") or "").split(",")))),
            "shared": _flag(s.get("shared")),
            "active": _flag(s.get("active")),
            "used_gb": _gb(s.get("used")),
            "total_gb": _gb(s.get("total")),
        }
        for s in sorted(storages, key=lambda s: s["storage"])
    ]


def zfs_rows(pools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "name": p["name"],
            "status": p.get("health"),
            "size_gb": _gb(p.get("size")),
            "used_gb": _gb(p.get("alloc")),
        }
        for p in sorted(pools, key=lambda p: p["name"])
    ]


def disk_rows(disks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def known(value: Any) -> str | None:
        text = str(value or "").strip()
        return None if text.lower() in ("", "unknown") else text

    return [
        {
            "device": d.get("devpath"),
            "model": known(d.get("model")),
            "serial": known(d.get("serial")),
            "kind": known(d.get("type")),
            "size_gb": _gb(d.get("size")),
            "used_for": known(d.get("used")),
        }
        for d in sorted(disks, key=lambda d: str(d.get("devpath")))
    ]


def interface_rows(interfaces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bridges, bonds and VLANs, and physical ports that have an address of their own. Other
    ports are named by the bridge or bond that uses them."""
    rows = []
    for i in sorted(interfaces, key=lambda i: i["iface"]):
        addresses = [a for a in (i.get("cidr") or i.get("address"), i.get("cidr6")) if a]
        kind = str(i.get("type") or "")
        if kind in ("eth", "unknown", "OVSPort") and not addresses:
            continue
        ports = i.get("bridge_ports") or i.get("slaves") or i.get("ovs_ports")
        ports = ports or i.get("ovs_bonds") or i.get("vlan-raw-device")
        # A VLAN interface can also be named after its parent: eno1.20
        tag = i.get("vlan-id") or i.get("ovs_tag")
        parent = re.fullmatch(r"(.+)\.(\d+)", i["iface"]) if kind == "vlan" else None
        if parent:
            ports, tag = ports or parent[1], tag or parent[2]
        rows.append(
            {
                "name": i["iface"],
                "kind": kind or None,
                "addresses": addresses,
                "gateway": i.get("gateway") or i.get("gateway6"),
                "attached_to": ports or None,
                "vlan": str(tag) if tag else None,
                "vlan_aware": _flag(i.get("bridge_vlan_aware")),
                "bond_mode": i.get("bond_mode"),
                "comment": mask_text(str(i.get("comments") or "")).strip() or None,
            }
        )
    return rows


def guest_needs(guest: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """The storages and bridges of `node` that this guest uses, for its runbook. Something the
    guest names but the node does not list is left out: the guest's own config still shows it.
    A part the scan could not read is named in `unreadable`; an older scan has no parts at all."""
    storages = {d.get("storage") for d in guest.get("disks") or []}
    bridges = {
        m.group(1)
        for value in (guest.get("network") or {}).values()
        if (m := re.search(r"(?:^|,)bridge=([^,]+)", str(value)))
    }
    storage, network = node.get("node_storage") or {}, node.get("node_network") or {}
    rows = storage.get("storages") or []
    interfaces = network.get("interfaces") or []
    needed = [
        {k: s.get(k) for k in ("name", "kind", "location", "content")}
        for s in rows
        if s["name"] in storages
    ]
    unreadable = []
    if storages - {None} and "storages" in storage.get("unreadable", []):
        unreadable.append("storages")
    if "locations" in storage.get("unreadable", []) and any(not s["location"] for s in needed):
        unreadable.append("locations")
    if bridges and "interfaces" in network.get("unreadable", []):
        unreadable.append("bridges")
    return {
        "storages": needed,
        "bridges": [
            {k: i.get(k) for k in ("name", "addresses", "attached_to", "vlan_aware", "comment")}
            for i in interfaces
            if i["name"] in bridges
        ],
        "unreadable": unreadable,
    }


def keep_needs(needs: dict[str, Any], earlier: dict[str, Any]) -> None:
    """Fill what this scan could not read from an earlier runbook, and say so in `kept`."""
    needs["kept"] = [part for part in needs.get("unreadable", []) if earlier.get(part)]
    needs.update({part: earlier[part] for part in needs["kept"]})
    if "locations" in needs.get("unreadable", []):
        known = {s["name"]: s.get("location") for s in earlier.get("storages") or []}
        for s in needs["storages"]:
            if not s["location"] and known.get(s["name"]):
                s["location"] = known[s["name"]]
                if "locations" not in needs["kept"]:
                    needs["kept"].append("locations")
