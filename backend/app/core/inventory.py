"""One view of a scan: what it saw, with attributes and relations (#132).

An entity belongs to a scan when the scan holds a snapshot of it. `Entity.last_seen_scan`
is not used for this: it can point to a scan that is still running or finished later.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlmodel import Session, select

from app.core.kinds import GUEST_KINDS, Kind, Rel
from app.models import Entity, EntitySnapshot, Relation, Scan

HOST_KINDS = (*GUEST_KINDS, Kind.DOCKER_HOST, Kind.LINUX_HOST)


def latest_scan(session: Session) -> Scan | None:
    """The latest finished scan; a scan in progress has no result yet."""
    return session.exec(
        select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
    ).first()


def latest_scan_id(session: Session) -> int | None:
    scan = latest_scan(session)
    return scan.id if scan else None


class Inventory:
    """A finished scan (the latest one unless given), indexed by entity."""

    def __init__(self, session: Session, scan: Scan | None = None):
        self.scan = scan if scan is not None else latest_scan(session)
        scan_id = self.scan.id if self.scan else -1
        in_scan = select(EntitySnapshot.entity_id).where(EntitySnapshot.scan_id == scan_id)
        self.entities: dict[int, Entity] = {
            e.id: e for e in session.exec(select(Entity).where(Entity.id.in_(in_scan)))
        }
        self.attributes: dict[int, dict[str, Any]] = {
            s.entity_id: s.attributes
            for s in session.exec(select(EntitySnapshot).where(EntitySnapshot.scan_id == scan_id))
        }
        # Every relation of the scan, also to entities of a source that failed: they are kept
        # for matching, and tell e.g. that a host runs on a guest that this scan did not see.
        self.relations: list[Relation] = list(
            session.exec(select(Relation).where(Relation.scan_id == scan_id))
        )
        self.out: dict[int, list[tuple[str, int]]] = defaultdict(list)
        self.into: dict[int, list[tuple[str, int]]] = defaultdict(list)
        for r in self.shown_relations():
            self.out[r.from_id].append((r.type, r.to_id))
            self.into[r.to_id].append((r.type, r.from_id))

    def shown_relations(self) -> list[Relation]:
        """Relations between entities this scan saw."""
        return [
            r for r in self.relations if r.from_id in self.entities and r.to_id in self.entities
        ]

    def by_kind_and_name(self) -> list[Entity]:
        return sorted(self.entities.values(), key=lambda e: (e.kind, e.name))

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

    def subtree(self, host_id: int) -> list[Entity]:
        """Everything that runs on the host, directly or through a Docker or Linux host."""
        seen, stack = {host_id}, [host_id]
        while stack:
            for child in self.sources(stack.pop(), Rel.RUNS_ON):
                if child not in seen:
                    seen.add(child)
                    stack.append(child)
        return [self.entities[i] for i in seen]
