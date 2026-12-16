"""Links entities across sources, e.g. a Docker host that is really a Proxmox VM."""

from __future__ import annotations

from app.collectors.base import CollectedEntity

# (source name, kind, external_id)
GlobalKey = tuple[str, str, str]


def match(entities: list[tuple[str, CollectedEntity]]) -> list[tuple[GlobalKey, GlobalKey, str]]:
    guests: dict[str, GlobalKey] = {}
    for source, e in entities:
        if e.kind in ("vm", "lxc"):
            for ip in e.attributes.get("ips") or []:
                guests[ip] = (source, e.kind, e.external_id)
            guests[e.name.lower()] = (source, e.kind, e.external_id)

    links = []
    for source, e in entities:
        if e.kind != "docker_host":
            continue
        for candidate in (e.attributes.get("address"), e.name.lower()):
            if candidate and candidate in guests:
                links.append(((source, e.kind, e.external_id), guests[candidate], "runs_on"))
                break
    return links
