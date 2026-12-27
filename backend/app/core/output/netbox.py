"""The machines of the latest scan as CSV files for the import of NetBox (issue #78).

Labdex does not talk to NetBox: it writes files, and the user imports them one after the other.
The columns are those of NetBox 4.7. A row refers to an earlier file by name, so names are
unique within a file.
"""

from __future__ import annotations

import io
import ipaddress
import zipfile
from collections import defaultdict
from typing import Any

from app.core.analysis.devices import DeviceType
from app.core.analysis.inventory import Inventory
from app.core.analysis.machines import (
    Machine,
    incomplete,
    machine_ids,
    machines,
    slug,
    unique_names,
)
from app.core.analysis.network import FORWARDERS, build_network
from app.core.output.ansible import host_address
from app.core.output.csv_cells import csv_text
from app.core.output.rackula import notes
from app.kinds import GUEST_KINDS, Kind

Row = dict[str, Any]
Tables = list[tuple[str, list[Row]]]

SITE = "Homelab"
MANUFACTURER = "Generic"
CLUSTER_TYPE = "Proxmox VE"
NAME_LIMIT = 64  # of a device or virtual machine in NetBox
# Labdex does not know the interface of an address outside of Proxmox; NetBox needs one.
PLACEHOLDER = "net0"
GUEST_ROLES = {Kind.VM: "Virtual machine", Kind.LXC: "LXC container"}
DEVICE_NAMES = {
    DeviceType.ACCESS_POINT: "Access point",
    DeviceType.UPS: "UPS",
    DeviceType.NAS: "NAS",
    DeviceType.SMART_PLUG: "Smart plug",
    DeviceType.OTHER: "Other device",
}
# (role, device type) of the machines a scan finds
HOST_NAMES = {
    Kind.NODE: ("Hypervisor", "Proxmox VE node"),
    Kind.LINUX_HOST: ("Server", "Linux host"),
    Kind.DOCKER_HOST: ("Server", "Docker host"),
}
INTERFACE_TYPES = {
    "bridge": "bridge",
    "OVSBridge": "bridge",
    "bond": "lag",
    "OVSBond": "lag",
    "vlan": "virtual",
    "OVSIntPort": "virtual",
}
# File name -> where it is imported in NetBox.
FILES = {
    "01-sites.csv": "Organization > Sites",
    "02-manufacturers.csv": "Devices > Manufacturers",
    "03-device-types.csv": "Devices > Device Types",
    "04-device-roles.csv": "Devices > Device Roles",
    "05-cluster-types.csv": "Virtualization > Cluster Types",
    "06-clusters.csv": "Virtualization > Clusters",
    "07-devices.csv": "Devices > Devices",
    "08-interfaces.csv": "Devices > Interfaces",
    "09-virtual-machines.csv": "Virtualization > Virtual Machines",
    "10-vm-interfaces.csv": "Virtualization > Interfaces",
    "11-ip-addresses.csv": "IPAM > IP Addresses",
    "12-services.csv": "IPAM > Services",
}
README = """\
NetBox import files, written by Labdex from its latest scan
{incomplete}
Import the files in this order: open the page in NetBox, choose Import, then Upload File, and
pick the file. Leave out objects that you have already. NetBox imports a file as a whole or not
at all, and says which row it does not accept.

{files}

- The columns are those of NetBox 4.7. Other versions can want other columns, above all for
  services.
- Everything is in one site, "{site}". Manufacturer and device types are placeholders, because
  no scan can tell them. Change them in NetBox.
- An interface called {placeholder} on a device is a placeholder too. If a VM or LXC has several
  interfaces, all of its addresses are on the first one.
- An address gets the prefix length of the Proxmox node network it is in, else /32 or /128.
- An address that several machines have is listed once, without an owner.
"""


def _role_and_type(m: Machine) -> tuple[str, str]:
    if m.entity.kind == Kind.DEVICE:
        kind = DeviceType(m.attrs["device_type"])
        name = DEVICE_NAMES.get(kind) or kind.value.capitalize()
        return name, name
    return HOST_NAMES[Kind(m.entity.kind)]


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0


def _status(value: Any) -> str:
    return "active" if value in (None, "running", "online") else "offline"


def _guest_size(attrs: dict[str, Any]) -> Row:
    guest = attrs.get("guest") or {}
    sockets = _number((guest.get("settings") or {}).get("sockets")) or 1
    disk_gb = sum(_number(d.get("size_gb")) for d in guest.get("disks") or [])
    return {
        "vcpus": int(_number(attrs.get("cores")) * sockets) or "",
        "memory": int(_number(attrs.get("memory_mb"))) or "",
        "disk": round(disk_gb * 1024) or "",
    }


def _interfaces(m: Machine) -> list[tuple[str, str, list[str]]]:
    """(name, type, addresses with prefix length) of each interface, at least one."""
    rows = [
        (i["name"], INTERFACE_TYPES.get(i.get("kind") or "", "other"), i.get("addresses") or [])
        for i in (m.attrs.get("node_network") or {}).get("interfaces") or []
    ]
    rows += [(name, "", []) for name in sorted(m.attrs.get("net") or {})]
    return rows or [(PLACEHOLDER, "other", [])]


def _addresses(m: Machine) -> dict[str, str]:
    """IP -> interface name."""
    interfaces = _interfaces(m)
    found: dict[str, str] = {}
    for name, _, addresses in interfaces:
        for address in addresses:
            found.setdefault(address.split("/")[0], name)
    seen_as = [m.attrs, *(attrs for _, attrs in m.layers)]
    for value in [
        *(ip for attrs in seen_as for ip in attrs.get("ips") or []),
        *(attrs.get("address") for attrs in seen_as),
    ]:
        found.setdefault(str(value or "").strip().strip("[]"), interfaces[0][0])
    result = {}
    for value, name in found.items():
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:  # `address` can be a host name
            continue
        if not (ip.is_loopback or ip.is_link_local or ip.is_unspecified):
            result.setdefault(str(ip), name)
    return result


def _networks(rows: list[Machine]) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """The networks the Proxmox nodes have an address in, smallest first."""
    found = set()
    for m in rows:
        for _, _, addresses in _interfaces(m):
            for address in addresses:
                try:
                    found.add(ipaddress.ip_interface(address).network)
                except ValueError:
                    continue
    return sorted(found, key=lambda n: (-n.prefixlen, str(n)))


def _owner_columns(m: Machine | None, name: str = "") -> Row:
    guest = m is not None and m.entity.kind in GUEST_KINDS
    return {"device": "" if guest else name, "virtual_machine": name if guest else ""}


def _ip_rows(rows: list[Machine], names: dict[int, str]) -> list[Row]:
    networks = _networks(rows)
    owners: dict[str, list[tuple[Machine, str]]] = defaultdict(list)
    primary: set[tuple[int, str]] = set()
    for m in rows:
        addresses = _addresses(m)
        first: dict[int, str] = {}
        for ip, interface in addresses.items():
            owners[ip].append((m, interface))
            first.setdefault(ipaddress.ip_address(ip).version, ip)
        preferred = host_address(m)
        if preferred in addresses:
            first[ipaddress.ip_address(preferred).version] = preferred
        primary.update((m.entity.id, ip) for ip in first.values())

    result = []
    for ip in sorted(owners, key=lambda i: (ipaddress.ip_address(i).version, _as_int(i))):
        address = ipaddress.ip_address(ip)
        network = next((n for n in networks if address in n), None)
        row: Row = {
            "address": f"{ip}/{network.prefixlen if network else address.max_prefixlen}",
            "status": "active",
        }
        if len(owners[ip]) == 1:
            [(m, interface)] = owners[ip]
            row |= _owner_columns(m, names[m.entity.id])
            is_primary = (m.entity.id, ip) in primary
            row |= {"interface": interface, "is_primary": str(is_primary).lower()}
            row["description"] = "from Labdex"
        else:
            used_by = ", ".join(sorted(names[m.entity.id] for m, _ in owners[ip]))
            row |= {**_owner_columns(None), "interface": "", "is_primary": ""}
            row["description"] = f"from Labdex, used by {used_by}"[:200]
        result.append(row)
    return result


def _as_int(ip: str) -> int:
    return int(ipaddress.ip_address(ip))


def _loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address.strip("[]").split("%")[0]).is_loopback
    except ValueError:
        return False


def _service_rows(inv: Inventory, rows: list[Machine], names: dict[int, str]) -> list[Row]:
    """Ports that other machines can reach: published by a container or listened on."""
    by_id = {m.entity.id: m for m in rows}
    machine_of = machine_ids(inv)
    relations = [(r.from_id, r.to_id, r.type) for r in inv.shown_relations()]
    ports: dict[tuple[int, str], set[str]] = defaultdict(set)
    for group in build_network(inv.entities, inv.attributes, relations)["ports"]:
        machine_id = machine_of.get(group["machine"]["id"])
        if machine_id not in by_id:
            continue
        published = {
            (p["port"], p["proto"]) for p in group["ports"] if p["by"]["kind"] == Kind.CONTAINER
        }
        for p in group["ports"]:
            process, container = p["by"]["process"], p["by"]["kind"] == Kind.CONTAINER
            forwarded = process in FORWARDERS and (p["port"], p["proto"]) in published
            if _loopback(p["address"]) or (not container and forwarded):
                continue
            name = p["by"]["name"] if container else process or f"port {p['port']}"
            ports[machine_id, name[:100]].add(f"{p['proto']}/{p['port']}")
    return [
        {
            "parent_object_type": "virtualization.virtualmachine"
            if by_id[machine_id].entity.kind in GUEST_KINDS
            else "dcim.device",
            "parent": names[machine_id],
            "name": name,
            "port_mappings": ",".join(sorted(found, key=lambda p: (int(p.split("/")[1]), p))),
            "description": "from Labdex",
        }
        for (machine_id, name), found in sorted(
            ports.items(), key=lambda item: (names[item[0][0]].lower(), item[0][1].lower())
        )
    ]


def _named(names: set[str], **columns: Any) -> list[Row]:
    return [{"name": name, "slug": slug(name), **columns} for name in sorted(names)]


def build_tables(inv: Inventory) -> Tables:
    rows = machines(inv)
    guests = [m for m in rows if m.entity.kind in GUEST_KINDS]
    devices = [m for m in rows if m.entity.kind not in GUEST_KINDS]
    names = unique_names((m.entity for m in devices), limit=NAME_LIMIT)
    names |= unique_names((m.entity for m in guests), limit=NAME_LIMIT)
    types = {m.entity.id: _role_and_type(m) for m in devices}
    clusters = {m.entity.source for m in rows if m.entity.kind in (Kind.NODE, *GUEST_KINDS)}

    device_rows, interface_rows, vm_rows, vm_interface_rows = [], [], [], []
    for m in devices:
        role, model = types[m.entity.id]
        name = names[m.entity.id]
        device_rows.append(
            {
                "name": name,
                "role": role,
                "manufacturer": MANUFACTURER,
                "device_type": model,
                "status": _status(m.attrs.get("status")),
                "site": SITE,
                "cluster": m.entity.source if m.entity.kind == Kind.NODE else "",
                "description": notes(m.entity.kind, m.attrs)[:200],
            }
        )
        interface_rows += [
            {"device": name, "name": interface, "type": kind}
            for interface, kind, _ in _interfaces(m)
        ]
    for m in guests:
        name = names[m.entity.id]
        same_source = m.node is not None and m.node.source == m.entity.source
        vm_rows.append(
            {
                "name": name,
                "status": _status(m.attrs.get("status")),
                "cluster": m.entity.source,
                "device": names.get(m.node.id, "") if same_source else "",
                "role": GUEST_ROLES[Kind(m.entity.kind)],
                **_guest_size(m.attrs),
                "description": f"VMID {m.attrs.get('vmid') or m.entity.external_id}, from Labdex",
            }
        )
        vm_interface_rows += [
            {"virtual_machine": name, "name": interface} for interface, _, _ in _interfaces(m)
        ]

    tables = [
        _named({SITE}, status="active"),
        _named({MANUFACTURER} if devices else set()),
        [
            {"manufacturer": MANUFACTURER, "model": model, "slug": slug(model), "u_height": 1}
            for model in sorted({model for _, model in types.values()})
        ],
        _named({role for role, _ in types.values()}, color="9e9e9e", vm_role="false")
        + _named(
            {GUEST_ROLES[Kind(m.entity.kind)] for m in guests}, color="9e9e9e", vm_role="true"
        ),
        _named({CLUSTER_TYPE} if clusters else set()),
        [{"name": name, "type": CLUSTER_TYPE, "status": "active"} for name in sorted(clusters)],
        device_rows,
        interface_rows,
        vm_rows,
        vm_interface_rows,
        _ip_rows(rows, names),
        _service_rows(inv, rows, names),
    ]
    return list(zip(FILES, tables, strict=True))


def netbox_zip(inv: Inventory) -> bytes:
    # NetBox refuses a file without rows.
    tables = [(name, rows) for name, rows in build_tables(inv) if rows]
    warning = (
        "\nThe latest scan could not read every source, so machines can be missing.\n"
        if incomplete(inv)
        else ""
    )
    width = max(map(len, FILES))
    readme = README.format(
        incomplete=warning,
        files="\n".join(f"  {name:<{width}}  {FILES[name]}" for name, _ in tables),
        site=SITE,
        placeholder=PLACEHOLDER,
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.txt", readme)
        for name, rows in tables:
            zf.writestr(name, csv_text([list(rows[0]), *(row.values() for row in rows)]))
    return buffer.getvalue()
