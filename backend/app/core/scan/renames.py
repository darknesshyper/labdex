"""Recognises a source that was renamed in config.yaml, so its entries keep their id.

Entities are identified by the name of their source. Without this, a renamed source would turn
everything it reads into new entries, and notes and runbook tasks would stay with the old ones.

config.yaml does not say that a name is new for an old source, so it is recognised by what it
reads. A rename is only accepted if nothing speaks against it: a wrong guess would put the notes
of one machine on another. Without it the old entries stay as they are, and renaming the source
back brings them up again.
"""

from __future__ import annotations

import logging

from sqlmodel import Session, func, select

from app.collectors.base import CollectedEntity
from app.core.analysis.inventory import latest_attributes
from app.kinds import Kind
from app.models import Entity, RunbookSnapshot, ScanSource

log = logging.getLogger(__name__)

# The machine or server a source reads. If two sources have one, they must share one.
MACHINE_KINDS = frozenset({"node", "docker_host", "linux_host", "dns_server"})


def _named_after_source(source: str, entity: Entity | CollectedEntity) -> bool:
    """Only a DNS server takes its ID from the source. A machine that happens to have the same
    name as its source, such as the Proxmox node `pve` in a source `pve`, keeps it."""
    return entity.kind == "dns_server" and entity.external_id == source


def _identity(source: str, entity: Entity | CollectedEntity, attributes: dict) -> tuple:
    """What stays the same about an entry when its source is renamed."""
    if _named_after_source(source, entity):
        return (entity.kind, None, attributes.get("address"), attributes.get("product"))
    return (entity.kind, entity.external_id, entity.name)


def _same_source(old: set[tuple], new: set[tuple]) -> bool:
    shared = old & new
    if 2 * len(shared) <= max(len(old), len(new)):
        return False
    machines = {i for i in old | new if i[0] in MACHINE_KINDS}
    return not machines or bool(machines & shared)


def _last_read(session: Session, source: str) -> set[tuple]:
    """Identities of what the source held when it was last read."""
    last = session.exec(
        select(func.max(Entity.last_seen_scan)).where(Entity.source == source)
    ).one()
    entities = session.exec(
        select(Entity).where(Entity.source == source, Entity.last_seen_scan == last)
    )
    return {
        _identity(
            source, e, latest_attributes(session, e) if _named_after_source(source, e) else {}
        )
        for e in entities
    }


def _rename(session: Session, old: str, new: str) -> None:
    # A source can be called like the one that devices entered by hand have; those stay.
    scanned = select(Entity).where(Entity.source == old, Entity.kind != Kind.DEVICE.value)
    for entity in session.exec(scanned):
        if _named_after_source(old, entity):
            entity.external_id = new
            if entity.name == old:
                entity.name = new
        entity.source = new
        session.add(entity)
    # The history moves along, so comparing scans and the sources page stay right.
    taken = set(session.exec(select(ScanSource.scan_id).where(ScanSource.source == new)))
    for row in session.exec(select(ScanSource).where(ScanSource.source == old)):
        if row.scan_id not in taken:
            row.source = new
            session.add(row)
    for snapshot in session.exec(select(RunbookSnapshot)):
        if old in snapshot.sources:
            snapshot.sources = sorted({new if s == old else s for s in snapshot.sources})
            session.add(snapshot)
    session.flush()


def adopt_renamed_sources(
    session: Session, configured: set[str], collected: list[tuple[str, CollectedEntity]]
) -> None:
    """Before a scan is stored: move the entries of a renamed source to its new name.

    Only for a source that has no entries yet, from one that is not configured anymore, and
    only if there is exactly one such pair."""
    known = set(session.exec(select(Entity.source).distinct()))
    new: dict[str, set[tuple]] = {}
    for source, entity in collected:
        if source not in known:
            new.setdefault(source, set()).add(_identity(source, entity, entity.attributes))
    if not new:
        return
    # Only names that a scan has read: not every entry has to come from a scan.
    read = set(session.exec(select(ScanSource.source).where(ScanSource.status == "ok").distinct()))
    old = {source: _last_read(session, source) for source in (known & read) - configured}
    pairs = [(o, n) for o in old for n in new if _same_source(old[o], new[n])]
    for o, n in pairs:
        if sum(p[0] == o for p in pairs) == 1 and sum(p[1] == n for p in pairs) == 1:
            log.info("Source %s is now called %s: keeping its entries", o, n)
            _rename(session, o, n)
