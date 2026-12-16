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

    linux_hosts: dict[str, GlobalKey] = {}
    for source, e in entities:
        if e.kind == "linux_host":
            for candidate in (e.attributes.get("address"), e.name.lower()):
                if candidate:
                    linux_hosts[candidate] = (source, e.kind, e.external_id)

    links = []
    for source, e in entities:
        if e.kind not in ("docker_host", "linux_host"):
            continue
        candidates = [c for c in (e.attributes.get("address"), e.name.lower()) if c]
        # Docker on a host we also read over SSH: Docker runs on that host, which runs on its VM.
        if e.kind == "docker_host":
            host = next((linux_hosts[c] for c in candidates if c in linux_hosts), None)
            if host:
                links.append(((source, e.kind, e.external_id), host, "runs_on"))
                continue
        guest = next((guests[c] for c in candidates if c in guests), None)
        if guest:
            links.append(((source, e.kind, e.external_id), guest, "runs_on"))
    return links
