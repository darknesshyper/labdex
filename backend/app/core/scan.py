"""Runs all collectors, stores snapshots and relations, and records what changed."""

from __future__ import annotations

import logging

from sqlmodel import Session, select

from app.collectors import get_collector
from app.collectors.base import CollectedEntity
from app.config import SourceConfig
from app.core.diff import attributes_hash, diff_attributes
from app.core.matcher import GlobalKey, match
from app.models import Change, Entity, EntitySnapshot, Relation, Scan, now

log = logging.getLogger(__name__)


def _latest_snapshot(session: Session, entity_id: int, before_scan: int) -> EntitySnapshot | None:
    return session.exec(
        select(EntitySnapshot)
        .where(EntitySnapshot.entity_id == entity_id, EntitySnapshot.scan_id < before_scan)
        .order_by(EntitySnapshot.scan_id.desc())
    ).first()


def run_scan(session: Session, sources: list[SourceConfig]) -> Scan:
    scan = Scan()
    session.add(scan)
    session.commit()
    session.refresh(scan)

    collected: list[tuple[str, CollectedEntity]] = []
    relations: list[tuple[GlobalKey, GlobalKey, str]] = []
    failed_sources: set[str] = set()
    for source in (s for s in sources if s.enabled):
        try:
            result = get_collector(source.type).collect(source)
        except Exception as exc:  # one broken source must not stop the scan
            log.exception("Collector %s failed", source.name)
            scan.errors = [*scan.errors, f"{source.name}: {exc}"]
            failed_sources.add(source.name)
            continue
        collected += [(source.name, e) for e in result.entities]
        relations += [
            ((source.name, *r.from_key), (source.name, *r.to_key), r.type) for r in result.relations
        ]
    relations += match(collected)

    ids: dict[GlobalKey, int] = {}
    for source_name, c in collected:
        entity = session.exec(
            select(Entity).where(
                Entity.source == source_name,
                Entity.kind == c.kind,
                Entity.external_id == c.external_id,
            )
        ).first()
        is_new = entity is None
        if is_new:
            entity = Entity(
                source=source_name,
                kind=c.kind,
                external_id=c.external_id,
                name=c.name,
                first_seen_scan=scan.id,
            )
        entity.name = c.name
        entity.last_seen_scan = scan.id
        session.add(entity)
        session.flush()
        ids[(source_name, c.kind, c.external_id)] = entity.id

        digest = attributes_hash(c.attributes)
        previous = None if is_new else _latest_snapshot(session, entity.id, scan.id)
        session.add(
            EntitySnapshot(
                entity_id=entity.id, scan_id=scan.id, attributes=c.attributes, hash=digest
            )
        )
        if is_new:
            session.add(Change(scan_id=scan.id, entity_id=entity.id, kind="added"))
        elif previous and previous.hash != digest:
            session.add(
                Change(
                    scan_id=scan.id,
                    entity_id=entity.id,
                    kind="modified",
                    diff=diff_attributes(previous.attributes, c.attributes),
                )
            )

    for from_key, to_key, rel_type in dict.fromkeys(relations):  # dedupe, keep order
        if from_key in ids and to_key in ids:
            session.add(
                Relation(scan_id=scan.id, from_id=ids[from_key], to_id=ids[to_key], type=rel_type)
            )

    # Entities seen in the previous scan but not now. Skip sources that failed this time,
    # otherwise a network hiccup would mark a whole host as removed.
    previous_scan = session.exec(
        select(Scan.id).where(Scan.id < scan.id).order_by(Scan.id.desc())
    ).first()
    gone = select(Entity).where(Entity.last_seen_scan == previous_scan)
    for entity in session.exec(gone) if previous_scan else []:
        if entity.source not in failed_sources:
            session.add(Change(scan_id=scan.id, entity_id=entity.id, kind="removed"))

    scan.finished_at = now()
    scan.status = "ok" if not scan.errors else ("partial" if collected else "failed")
    session.add(scan)
    session.commit()
    session.refresh(scan)
    return scan
