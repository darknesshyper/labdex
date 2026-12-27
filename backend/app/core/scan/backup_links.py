"""Links from each backup datastore to its machine and to the guests it holds backups of (#60)."""

from __future__ import annotations

from app.collectors.base import CollectedEntity
from app.core.analysis.backups import assign
from app.core.scan.upstreams import Index
from app.kinds import GUEST_KINDS, Kind, Rel

GlobalKey = tuple[str, str, str]


def resolve_backups(
    entities: list[tuple[str, CollectedEntity]],
) -> list[tuple[GlobalKey, GlobalKey, str]]:
    """Links from each datastore to the guests it holds backups of and to its own machine."""
    stores, guests = [], []
    guest_ips, linux_hosts, docker_hosts = Index(), Index(), Index()
    for source, e in entities:
        key = (source, e.kind, e.external_id)
        if e.kind == Kind.BACKUP_STORE:
            stores.append((key, e.attributes))
        elif e.kind in GUEST_KINDS:
            guests.append((key, e.kind, e.external_id, e.name))
            guest_ips.add(e.attributes.get("ips") or [], key)
        elif e.kind == Kind.LINUX_HOST:
            linux_hosts.add([e.attributes.get("address")], key)
        elif e.kind == Kind.DOCKER_HOST:
            docker_hosts.add([e.attributes.get("address")], key)

    links: list[tuple[GlobalKey, GlobalKey, str]] = []
    for store, attrs in stores:
        address = attrs.get("address")
        for index in (guest_ips, linux_hosts, docker_hosts):
            if index.ambiguous(address):
                break  # guessing the next level would name the wrong machine
            if machine := index.get(address):
                links.append((store, machine, Rel.RUNS_ON.value))
                break
    found, _ = assign(stores, guests)
    for guest, rows in found.items():
        links += [(s, guest, Rel.BACKS_UP.value) for s in dict.fromkeys(s for s, _ in rows)]
    return links
