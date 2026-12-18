"""Who uses which IP address and port, and where they clash (issue #86).

Built from data Labdex already has: guest IPs from Proxmox, host addresses from Docker and
SSH sources, published container ports, listening ports from `ss`, DNS records and DHCP leases.
"""

from __future__ import annotations

import ipaddress
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, select

from app.models import Entity, EntitySnapshot, Relation, Scan

# Entities that *have* an address. DNS records and leases only point at one.
MACHINE_KINDS = ("vm", "lxc", "linux_host", "docker_host")
# These sit on top of a guest; follow runs_on to find the machine they belong to.
LAYER_KINDS = ("linux_host", "docker_host")
WILDCARD = {"0.0.0.0", "::", "*", ""}
# Listeners that only forward for a container; the container entry already covers them.
FORWARDERS = {None, "", "docker-proxy", "rootlessport"}


def _ip(value: Any) -> str | None:
    try:
        return str(ipaddress.ip_address(str(value).strip().strip("[]")))
    except ValueError:
        return None


def _sort_key(ip: str) -> tuple[int, int]:
    addr = ipaddress.ip_address(ip)
    return (addr.version, int(addr))


def _ref(e: Entity) -> dict[str, Any]:
    return {"id": e.id, "name": e.name, "kind": e.kind}


def _published(port: str) -> tuple[str, int, str] | None:
    """Docker's "0.0.0.0:8080->80/tcp" -> ("0.0.0.0", 8080, "tcp")."""
    try:
        host_part, container_part = port.split("->", 1)
        address, _, host_port = host_part.rpartition(":")
        proto = container_part.rpartition("/")[2] or "tcp"
        return address.strip("[]"), int(host_port), proto
    except ValueError:
        return None


def _family(address: str) -> int | None:
    """4 or 6 for an IP, None for "any address" written as "*" or empty."""
    if address in {"*", ""}:
        return None
    try:
        return ipaddress.ip_address(address.strip("[]")).version
    except ValueError:
        return None


def _overlaps(a: str, b: str) -> bool:
    """Whether two binds on the same port collide. 0.0.0.0 covers IPv4 only; :: covers both
    (Linux binds it dual-stack by default)."""
    if a in {"*", ""} or b in {"*", ""} or "::" in (a, b):
        return True
    if "0.0.0.0" in (a, b):
        return _family(a) == _family(b) == 4
    return _ip(a) == _ip(b)


def _owner(row: dict[str, Any]) -> tuple[int, Any]:
    return (row["by"]["id"], row["by"].get("process"))


def build_network(
    entities: dict[int, Entity],
    attributes: dict[int, dict[str, Any]],
    relations: Iterable[tuple[int, int, str]],
) -> dict[str, Any]:
    runs_on: dict[int, list[int]] = defaultdict(list)
    for src, dst, rel in relations:
        if rel == "runs_on":
            runs_on[src].append(dst)

    def machine(entity_id: int) -> int:
        """The guest or host an entity really lives on (a Docker host inside a VM -> the VM)."""
        seen = set()
        current = entity_id
        while current not in seen:
            seen.add(current)
            e = entities.get(current)
            if e is None or (e.kind not in LAYER_KINDS and e.kind in MACHINE_KINDS):
                return current
            nxt = next(
                (
                    t
                    for t in runs_on.get(current, [])
                    if entities.get(t) and entities[t].kind in MACHINE_KINDS
                ),
                None,
            )
            if nxt is None:
                return current
            current = nxt
        return current

    owners: dict[str, list[int]] = defaultdict(list)
    pointers: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for eid, e in entities.items():
        attrs = attributes.get(eid) or {}
        if e.kind in ("vm", "lxc"):
            for ip in attrs.get("ips") or []:
                if parsed := _ip(ip):
                    owners[parsed].append(eid)
        elif e.kind in LAYER_KINDS:
            if parsed := _ip(attrs.get("address")):
                owners[parsed].append(eid)
        elif e.kind == "dhcp_lease":
            if parsed := _ip((attrs.get("dhcp") or {}).get("ip")):
                pointers[parsed].append((eid, "dhcp"))
        elif e.kind == "dns_record":
            for answer in (attrs.get("dns") or {}).get("answers") or []:
                if parsed := _ip(answer):
                    pointers[parsed].append((eid, "dns"))

    addresses, conflicts = [], []
    for ip in sorted(set(owners) | set(pointers), key=_sort_key):
        ids = sorted(set(owners.get(ip, [])))
        machines = sorted({machine(i) for i in ids})
        clash = len(machines) > 1
        addresses.append(
            {
                "ip": ip,
                "used_by": [_ref(entities[i]) for i in ids],
                "named_by": [
                    {**_ref(entities[i]), "via": via}
                    for i, via in sorted(set(pointers.get(ip, [])))
                ],
                "conflict": clash,
            }
        )
        if clash:
            conflicts.append(
                {"type": "ip", "ip": ip, "entities": [_ref(entities[m]) for m in machines]}
            )

    # Ports, per machine.
    listeners: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for eid, e in entities.items():
        attrs = attributes.get(eid) or {}
        if e.kind == "container":
            host = next(iter(runs_on.get(eid, [])), None)
            if host is None:
                continue
            for port in (attrs.get("network") or {}).get("ports") or []:
                if parsed := _published(port):
                    address, number, proto = parsed
                    listeners[machine(host)].append(
                        {
                            "address": address,
                            "port": number,
                            "proto": proto,
                            "by": _ref(e),
                            "forwarder": False,
                        }
                    )
        elif e.kind == "linux_host":
            for p in attrs.get("listening_ports") or []:
                try:
                    number = int(p.get("port"))
                except (TypeError, ValueError):
                    continue
                process = p.get("process")
                listeners[machine(eid)].append(
                    {
                        "address": str(p.get("address") or ""),
                        "port": number,
                        "proto": "tcp",
                        "by": {**_ref(e), "process": process},
                        "forwarder": process in FORWARDERS,
                    }
                )

    ports = []
    for mid in sorted(listeners, key=lambda m: entities[m].name.lower()):
        rows = sorted(listeners[mid], key=lambda r: (r["port"], r["proto"], r["address"]))
        groups: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            groups[(r["port"], r["proto"])].append(r)
        for (number, proto), group in groups.items():
            real = [r for r in group if not r["forwarder"]]
            clashing: list[dict[str, Any]] = []
            for i, a in enumerate(real):
                for b in real[i + 1 :]:
                    if _owner(a) == _owner(b):
                        continue
                    if _overlaps(a["address"], b["address"]):
                        # By identity: two equal rows of one service are both marked.
                        clashing += [r for r in (a, b) if not any(r is c for c in clashing)]
            if clashing:
                seen: dict[tuple[int, Any], dict[str, Any]] = {}
                for r in clashing:
                    r["conflict"] = True
                    seen.setdefault(_owner(r), r["by"])
                conflicts.append(
                    {
                        "type": "port",
                        "port": number,
                        "proto": proto,
                        "machine": _ref(entities[mid]),
                        "entities": list(seen.values()),
                    }
                )
        ports.append(
            {
                "machine": _ref(entities[mid]),
                "ports": [
                    {k: v for k, v in r.items() if k != "forwarder"}
                    | {"conflict": r.get("conflict", False)}
                    for r in rows
                ],
            }
        )
    return {"addresses": addresses, "ports": ports, "conflicts": conflicts}


def network_overview(session: Session, scan: Scan | None = None) -> dict[str, Any]:
    """The network of `scan`, or of the latest finished scan. A scan that could not read
    every source says so: missing sources can hide conflicts."""
    if scan is None:
        scan = session.exec(
            select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
        ).first()
    if scan is None:
        return {"addresses": [], "ports": [], "conflicts": [], "incomplete": False, "errors": []}
    snaps = session.exec(select(EntitySnapshot).where(EntitySnapshot.scan_id == scan.id)).all()
    attributes = {s.entity_id: s.attributes for s in snaps}
    entities = {
        e.id: e for e in session.exec(select(Entity).where(Entity.id.in_(list(attributes))))
    }
    relations = session.exec(
        select(Relation.from_id, Relation.to_id, Relation.type).where(Relation.scan_id == scan.id)
    ).all()
    return build_network(entities, attributes, relations) | {
        "incomplete": scan.status != "ok",
        "errors": list(scan.errors or []),
    }
