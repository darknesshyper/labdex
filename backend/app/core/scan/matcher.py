"""Links entities across sources, e.g. a Docker host that is really a Proxmox VM."""

from __future__ import annotations

from collections.abc import Iterable

from app.collectors.base import CollectedEntity
from app.core.scan.backup_links import resolve_backups
from app.core.scan.monitors import resolve_monitors
from app.core.scan.names import resolve_names
from app.core.scan.public import resolve_public
from app.core.scan.upstreams import Backends
from app.core.scan.upstreams import norm as _norm
from app.core.scan.upstreams import resolve as resolve_upstreams

# (source name, kind, external_id)
GlobalKey = tuple[str, str, str]


def match(
    entities: list[tuple[str, CollectedEntity]],
    relations: Iterable[tuple[GlobalKey, GlobalKey, str]] = (),
) -> list[tuple[GlobalKey, GlobalKey, str]]:
    guests: dict[str, GlobalKey] = {}
    ambiguous: set[str] = set()
    for source, e in entities:
        if e.kind in ("vm", "lxc"):
            key = (source, e.kind, e.external_id)
            for candidate in map(_norm, [*(e.attributes.get("ips") or []), e.name]):
                # An address or name that two guests share proves nothing: skip it.
                if candidate in guests and guests[candidate] != key:
                    ambiguous.add(candidate)
                guests[candidate] = key
    for candidate in ambiguous:
        del guests[candidate]

    linux_hosts: dict[str, GlobalKey] = {}
    for source, e in entities:
        if e.kind == "linux_host":
            for candidate in (e.attributes.get("address"), e.name):
                if candidate:
                    linux_hosts[_norm(candidate)] = (source, e.kind, e.external_id)

    links = []
    for source, e in entities:
        if e.kind not in ("docker_host", "linux_host"):
            continue
        candidates = [_norm(c) for c in (e.attributes.get("address"), e.name) if c]
        # Docker on a host we also read over SSH: Docker runs on that host, which runs on its VM.
        if e.kind == "docker_host":
            host = next((linux_hosts[c] for c in candidates if c in linux_hosts), None)
            if host:
                links.append(((source, e.kind, e.external_id), host, "runs_on"))
                continue
        guest = next((guests[c] for c in candidates if c in guests), None)
        if guest:
            links.append(((source, e.kind, e.external_id), guest, "runs_on"))
    # Domains -> containers/services; uses the runs_on links found so far.
    backends = Backends(entities, [*relations, *links])
    links += resolve_upstreams(entities, backends)
    # Public hostnames -> what a tunnel opens; uses the routes of the proxies found so far.
    links += resolve_public(entities, backends, [*relations, *links])
    # Monitors -> the domain, container, service or machine they watch.
    links += resolve_monitors(entities, backends)
    # DNS records and DHCP leases -> the machine with that address.
    links += resolve_names(entities)
    # Backup datastores -> the guests they hold backups of.
    return links + resolve_backups(entities)
