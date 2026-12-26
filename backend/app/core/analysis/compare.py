"""Compare any two scans, e.g. now and before an upgrade (issue #99).

The changes stored per scan always compare with the scan before. Adding them up would list an
entity once per scan in between, so the two states are compared directly.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, func, select

from app.core.analysis.diff import diff_attributes
from app.models import Entity, EntitySnapshot, Scan, ScanSource


def _read_in(session: Session, scan_id: int) -> dict[str, int | None]:
    """The scan that tells what each source looked like in ``scan_id``: that scan itself, or
    the last one before it that read the source if it failed. None: no such scan is kept."""
    sources = session.exec(select(Entity.source).distinct()).all()
    failed = set(
        session.exec(
            select(ScanSource.source).where(
                ScanSource.scan_id == scan_id, ScanSource.status == "failed"
            )
        )
    )
    result: dict[str, int | None] = {}
    for source in sources:
        if source not in failed:
            result[source] = scan_id
            continue
        # Scans from before the ScanSource table only have snapshots; a source that was read
        # but had nothing only has the ScanSource row. The newer of both is right.
        with_entities = session.exec(
            select(func.max(EntitySnapshot.scan_id))
            .join(Entity)
            .where(Entity.source == source, EntitySnapshot.scan_id < scan_id)
        ).one()
        read = session.exec(
            select(func.max(ScanSource.scan_id)).where(
                ScanSource.source == source,
                ScanSource.status == "ok",
                ScanSource.scan_id < scan_id,
            )
        ).one()
        last = max((s for s in (with_entities, read) if s is not None), default=None)
        result[source] = last if last and _all_kept(session, last, scan_id) else None
    return result


def _all_kept(session: Session, first: int, last: int) -> bool:
    """Whether retention deleted no scan between these two. A deleted one may have read the
    source last, so what is still there could be out of date."""
    kept = session.exec(
        select(func.count()).select_from(Scan).where(Scan.id > first, Scan.id < last)
    ).one()
    return kept == last - first - 1


def _state(session: Session, read_in: dict[str, int | None]) -> dict[int, tuple[int, str]]:
    """Entity id -> (snapshot id, hash) of everything that existed."""
    state: dict[int, tuple[int, str]] = {}
    for scan_id in {s for s in read_in.values() if s is not None}:
        sources = [name for name, s in read_in.items() if s == scan_id]
        rows = session.exec(
            select(EntitySnapshot.entity_id, EntitySnapshot.id, EntitySnapshot.hash)
            .join(Entity)
            .where(EntitySnapshot.scan_id == scan_id, Entity.source.in_(sources))
        )
        state |= {entity_id: (snapshot_id, digest) for entity_id, snapshot_id, digest in rows}
    return state


def compare_scans(session: Session, old: Scan, new: Scan) -> list[dict[str, Any]]:
    """What is different in ``new``, each entity once, in the form of ``GET /api/changes``.

    A source that failed in one of the scans counts with what it had when it was last read, so
    an unreachable host does not look removed. If no such scan is kept, its entities are left
    out rather than reported as added or removed."""
    old_read, new_read = _read_in(session, old.id), _read_in(session, new.id)
    before, after = _state(session, old_read), _state(session, new_read)
    ids = [i for i in before.keys() | after.keys() if before.get(i) != after.get(i)]
    entities: dict[int, Entity] = {}
    for chunk in (ids[i : i + 500] for i in range(0, len(ids), 500)):
        entities |= {e.id: e for e in session.exec(select(Entity).where(Entity.id.in_(chunk)))}

    changes = []
    for entity in sorted(entities.values(), key=lambda e: (e.kind, e.name.lower(), e.id)):
        a, b = before.get(entity.id), after.get(entity.id)
        diff: dict[str, Any] = {}
        if a is None:
            if old_read[entity.source] is None and (entity.first_seen_scan or 0) <= old.id:
                continue
            kind = "added"
        elif b is None:
            if new_read[entity.source] is None:
                continue
            kind = "removed"
        elif a[1] == b[1]:
            continue
        else:
            kind = "modified"
            diff = diff_attributes(
                session.get(EntitySnapshot, a[0]).attributes,
                session.get(EntitySnapshot, b[0]).attributes,
            )
            if not diff:  # hashes of older scans may include what now counts as a reading
                continue
        changes.append(
            {
                "kind": kind,
                "diff": diff,
                "entity": {"id": entity.id, "kind": entity.kind, "name": entity.name},
            }
        )
    return changes
