"""Links the monitors of Uptime Kuma to what they watch (#103).

An address belongs to the domain of that name, else to whatever answers there, found the same
way as for a reverse proxy (app.core.scan.upstreams), or to the Proxmox node there. A local DNS name counts as its address when it
has exactly one. Addresses outside the homelab stay without a link.
"""

from __future__ import annotations

from collections import defaultdict

from app.collectors.base import CollectedEntity
from app.collectors.monitoring import host_and_port
from app.core.scan.upstreams import Backends, Index
from app.kinds import Kind, Rel

GlobalKey = tuple[str, str, str]


def resolve_monitors(
    entities: list[tuple[str, CollectedEntity]], backends: Backends
) -> list[tuple[GlobalKey, GlobalKey, str]]:
    monitors = [(source, e) for source, e in entities if e.kind == Kind.MONITOR]
    if not monitors:
        return []
    domains, nodes = Index(), Index()
    answers: dict[str, set[str]] = defaultdict(set)
    for source, e in entities:
        if e.kind == Kind.DOMAIN:
            domains.add([e.name], (source, e.kind, e.external_id))
        elif e.kind == Kind.NODE:
            interfaces = (e.attributes.get("node_network") or {}).get("interfaces") or []
            addresses = [a.split("/")[0] for i in interfaces for a in i.get("addresses") or []]
            nodes.add([e.name, *addresses], (source, e.kind, e.external_id))
        elif e.kind == Kind.DNS_RECORD:
            answers[e.name.lower()].update((e.attributes.get("dns") or {}).get("answers") or [])

    def find(host: str, port: int | None) -> GlobalKey | None:
        return backends.find(host, port) or nodes.get(host)

    links = []
    for source, e in monitors:
        host, port = host_and_port(e.attributes.get("monitored_address"))
        if not host:
            continue
        target = domains.get(host) or find(host, port)
        if target is None and len(answers[host]) == 1:
            target = find(next(iter(answers[host])), port)
        if target:
            links.append(((source, e.kind, e.external_id), target, Rel.MONITORS.value))
    return links
