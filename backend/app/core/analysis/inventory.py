"""One view of a scan: what it saw, with attributes and relations (#132).

An entity belongs to a scan when the scan holds a snapshot of it. `Entity.last_seen_scan`
is not used for this: it can point to a scan that is still running or finished later.
Devices entered by hand (#98) have no snapshots and belong to every scan.
"""

from __future__ import annotations

from collections import defaultdict
from functools import cached_property
from typing import Any

from sqlalchemy import Row
from sqlmodel import Session, select

from app.core.analysis.backups import GuestBackups, guest_backups
from app.core.analysis.devices import all_devices, device_attributes, existing, manual_links
from app.core.analysis.impact import Edges, dependents_in, impact_edges
from app.core.analysis.source_results import failed_sources, last_reads
from app.kinds import GUEST_KINDS, Kind, Rel
from app.models import Device, Entity, EntitySnapshot, Relation, Scan

HOST_KINDS = (*GUEST_KINDS, Kind.DOCKER_HOST, Kind.LINUX_HOST)

Link = Row[tuple[int, int, str]]  # from_id, to_id and type of a relation


def latest_scan(session: Session) -> Scan | None:
    """The latest finished scan; a scan in progress has no result yet."""
    return session.exec(
        select(Scan).where(Scan.status != "running").order_by(Scan.id.desc()).limit(1)
    ).first()


def latest_scan_id(session: Session) -> int | None:
    scan = latest_scan(session)
    return scan.id if scan else None


def latest_attributes(session: Session, entity: Entity) -> dict[str, Any]:
    """What the scan that last saw the entity recorded, without reading its older snapshots."""
    if entity.kind == Kind.DEVICE:
        device = session.get(Device, entity.id)
        return device_attributes(device) if device else {}
    return (
        session.exec(
            select(EntitySnapshot.attributes).where(
                EntitySnapshot.scan_id == entity.last_seen_scan,
                EntitySnapshot.entity_id == entity.id,
            )
        ).first()
        or {}
    )


def relations_in(session: Session, scan: Scan | None) -> list[Link]:
    """Every relation of the scan, also to entities of a source that failed: they are kept
    for matching, and tell e.g. that a host runs on a guest that this scan did not see.
    Relations entered by hand are added under the same rule, so none leads to a removed entry."""
    scan_id = scan.id if scan else -1
    found = list(
        session.exec(
            select(Relation.from_id, Relation.to_id, Relation.type).where(
                Relation.scan_id == scan_id
            )
        )
    )
    manual = manual_links(session)
    if not manual:
        return found
    ends = {i for link in manual for i in link[:2]}
    # An entry of a source that failed counts as long as the source had it when it was last
    # read; one that was already gone then stays hidden.
    failed = failed_sources(session, scan)
    read = last_reads(session, failed, scan_id)
    known = {
        e.id
        for e in session.exec(select(Entity).where(Entity.id.in_(existing(session, ends))))
        if e.kind == Kind.DEVICE
        or (e.source in failed and (e.last_seen_scan or 0) >= read.get(e.source, 0))
    }
    known.update(
        session.exec(
            select(EntitySnapshot.entity_id).where(
                EntitySnapshot.scan_id == scan_id, EntitySnapshot.entity_id.in_(ends)
            )
        )
    )
    present = {tuple(link) for link in found}
    return found + [
        m for m in manual if m.from_id in known and m.to_id in known and tuple(m) not in present
    ]


class Inventory:
    """A finished scan (the latest one unless given) plus the devices entered by hand, indexed
    by entity."""

    def __init__(self, session: Session, scan: Scan | None = None):
        self.scan = scan if scan is not None else latest_scan(session)
        self._session = session
        self._scan_id = scan_id = self.scan.id if self.scan else -1
        in_scan = select(EntitySnapshot.entity_id).where(EntitySnapshot.scan_id == scan_id)
        self.entities: dict[int, Entity] = {
            e.id: e for e in session.exec(select(Entity).where(Entity.id.in_(in_scan)))
        }
        devices = all_devices(session)
        self.entities.update({e.id: e for e, _ in devices})
        self._devices = {e.id: attributes for e, attributes in devices}
        self.relations: list[Link] = relations_in(session, self.scan)
        self.out: dict[int, list[tuple[str, int]]] = defaultdict(list)
        self.into: dict[int, list[tuple[str, int]]] = defaultdict(list)
        for r in self.shown_relations():
            self.out[r.from_id].append((r.type, r.to_id))
            self.into[r.to_id].append((r.type, r.from_id))

    def shown_relations(self) -> list[Link]:
        """Relations between entities this scan saw, devices included."""
        return [
            r for r in self.relations if r.from_id in self.entities and r.to_id in self.entities
        ]

    def by_kind_and_name(self) -> list[Entity]:
        return sorted(self.entities.values(), key=lambda e: (e.kind, e.name))

    @cached_property
    def attributes(self) -> dict[int, dict[str, Any]]:
        """Read on first use: by far the largest part of a scan, and lists do without it."""
        rows = self._session.exec(
            select(EntitySnapshot.entity_id, EntitySnapshot.attributes).where(
                EntitySnapshot.scan_id == self._scan_id
            )
        )
        return dict(rows.all()) | self._devices

    # The indexes below are for code that runs once per host or per entity: walking the
    # whole scan each time adds up to seconds in a large homelab.
    @cached_property
    def by_kind(self) -> dict[str, list[Entity]]:
        kinds: dict[str, list[Entity]] = defaultdict(list)
        for e in self.entities.values():
            kinds[e.kind].append(e)
        return kinds

    @cached_property
    def backups(self) -> dict[int, GuestBackups] | None:
        """Per VM and LXC, its backups; None without a Proxmox Backup Server (#60)."""
        return guest_backups(self)

    @cached_property
    def places(self) -> dict[int, dict[str, Any]]:
        """Per host, its place in the order to rebuild several machines (#230)."""
        from app.core.analysis.rebuild_order import host_places  # it needs this module

        return host_places(self)

    @cached_property
    def _impact_edges(self) -> Edges:
        return impact_edges(self.shown_relations())

    def dependents(self, entity_id: int) -> list[dict[str, Any]]:
        """Everything that is affected if the entity is down (#87)."""
        return dependents_in(self._impact_edges, entity_id)

    def attrs(self, entity_id: int) -> dict[str, Any]:
        return self.attributes.get(entity_id) or {}

    def targets(self, entity_id: int, rel: str) -> list[int]:
        return [t for r, t in self.out[entity_id] if r == rel]

    def sources(self, entity_id: int, rel: str) -> list[int]:
        return [s for r, s in self.into[entity_id] if r == rel]

    def hosts(self) -> list[Entity]:
        """Guests, plus Docker and Linux hosts that do not run on a known guest."""

        def on_guest(entity_id: int) -> bool:
            # Follow runs_on all the way up: Docker -> Linux host -> VM is still on the VM.
            seen, stack = {entity_id}, [entity_id]
            while stack:
                for t in self.targets(stack.pop(), Rel.RUNS_ON):
                    if self.entities[t].kind in GUEST_KINDS:
                        return True
                    if t not in seen:
                        seen.add(t)
                        stack.append(t)
            return False

        def is_host(e: Entity) -> bool:
            if e.kind in GUEST_KINDS:
                return True
            return e.kind in HOST_KINDS and not on_guest(e.id)

        hosts = [e for e in self.entities.values() if is_host(e)]
        return sorted(hosts, key=lambda e: (e.name.lower(), e.kind))

    def host(self, entity_id: int) -> Entity | None:
        """The entity if it is one of the hosts, i.e. has a runbook of its own."""
        return next((h for h in self.hosts() if h.id == entity_id), None)

    def subtree(self, host_id: int) -> list[Entity]:
        """Everything that runs on the host, directly or through a Docker or Linux host."""
        seen, stack = {host_id}, [host_id]
        while stack:
            for child in self.sources(stack.pop(), Rel.RUNS_ON):
                if child not in seen:
                    seen.add(child)
                    stack.append(child)
        return [self.entities[i] for i in seen]
