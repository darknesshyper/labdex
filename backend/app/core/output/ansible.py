"""The machines of the latest scan as an Ansible inventory in YAML (issue #78).

Groups: one per kind of machine, `node_<name>` for the guests of a Proxmox node,
`compose_<project>` for the machines a Compose project runs on and `not_running`.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

import yaml

from app.core.analysis.inventory import Inventory
from app.core.analysis.machines import (
    Machine,
    incomplete,
    machine_ids,
    machines,
    slug,
    unique_names,
)
from app.kinds import Kind, Rel

KIND_GROUPS = {
    Kind.NODE: "proxmox_nodes",
    Kind.VM: "vms",
    Kind.LXC: "lxcs",
    Kind.DOCKER_HOST: "docker_hosts",
    Kind.LINUX_HOST: "linux_hosts",
}
GROUPS = {"all", "ungrouped", *KIND_GROUPS.values(), "not_running"}
RUNNING = {None, "", "running", "online"}
HEADER = """\
# Ansible inventory written by Labdex from its latest scan. Do not edit: download it again.
# Keep your own variables in group_vars/ and host_vars/ next to this file.
"""
INCOMPLETE = "# The latest scan could not read every source, so machines can be missing.\n"


def _host_name(name: str) -> str:
    """Without characters that Ansible reads as a range, a pattern or a template, and never
    the name of a group: Ansible would mix up the two."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._") or "host"
    group = name in GROUPS or name.startswith(("node_", "compose_"))
    return f"{name}-host" if group else name


def _address(value: Any) -> str | None:
    """An address or host name to connect to; not one that only means "this machine"."""
    text = str(value or "").strip().strip("[]")
    if not re.fullmatch(r"[A-Za-z0-9.:_-]+", text) or text.lower() == "localhost":
        return None
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return text
    return None if ip.is_loopback or ip.is_unspecified or ip.is_link_local else str(ip)


def host_address(machine: Machine) -> str | None:
    """Where to reach the machine: the address Labdex uses itself, else its first IPv4."""
    for _, attrs in [*machine.layers, (machine.entity, machine.attrs)]:
        if found := _address(attrs.get("address")):
            return found
    interfaces = (machine.attrs.get("node_network") or {}).get("interfaces") or []
    # On a node, the interface with the gateway is the one other networks reach.
    interfaces = sorted(interfaces, key=lambda i: not i.get("gateway"))
    ips = [a.split("/")[0] for i in interfaces for a in i.get("addresses") or []]
    for attrs in [machine.attrs, *(attrs for _, attrs in machine.layers)]:
        ips += attrs.get("ips") or []
    found = [a for ip in ips if (a := _address(ip))]
    return next((a for a in found if ":" not in a), found[0] if found else None)


def build_inventory(inv: Inventory) -> dict[str, Any]:
    # A device entered by hand, such as a UPS, only counts when a host runs on it.
    rows = [m for m in machines(inv) if m.kinds & KIND_GROUPS.keys()]
    names = unique_names((m.entity for m in rows), _host_name)
    hosts: dict[str, dict[str, str]] = {}
    groups: dict[str, set[str]] = {}
    for m in rows:
        name = names[m.entity.id]
        address = host_address(m)
        hosts[name] = {"ansible_host": address} if address else {}
        for kind in m.kinds:
            if kind in KIND_GROUPS:
                groups.setdefault(KIND_GROUPS[Kind(kind)], set()).add(name)
        if m.node:
            groups.setdefault(f"node_{slug(m.node.name, '_')}", set()).add(name)
        if m.attrs.get("status") not in RUNNING:
            groups.setdefault("not_running", set()).add(name)

    machine_of = machine_ids(inv)
    for container in inv.by_kind.get(Kind.CONTAINER, []):
        project = (inv.attrs(container.id).get("compose") or {}).get("project")
        for host in inv.targets(container.id, Rel.RUNS_ON) if project else []:
            if name := names.get(machine_of.get(host)):
                groups.setdefault(f"compose_{slug(project, '_')}", set()).add(name)

    order = [*KIND_GROUPS.values(), "not_running"]
    ordered = sorted(groups, key=lambda g: (order.index(g) if g in order else len(order), g))
    return {
        "all": {
            "hosts": hosts,
            "children": {g: {"hosts": {h: {} for h in sorted(groups[g])}} for g in ordered},
        }
    }


def ansible_yaml(inv: Inventory) -> str:
    text = yaml.safe_dump(build_inventory(inv), sort_keys=False, allow_unicode=True)
    return HEADER + (INCOMPLETE if incomplete(inv) else "") + text
