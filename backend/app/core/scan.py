"""Runs all collectors, stores snapshots and relations, and records what changed."""

from __future__ import annotations

import logging
import time

from sqlmodel import Session, select

from app.collectors import get_collector
from app.collectors.base import CollectedEntity
from app.config import SourceConfig
from app.core.diff import attributes_hash, diff_attributes
from app.core.masking import mask_url_credentials
from app.core.matcher import GlobalKey, match
from app.core.runbook import refresh_runbook_snapshots
from app.models import Change, Entity, EntitySnapshot, Relation, Scan, ScanSource, now

log = logging.getLogger(__name__)


def _latest_snapshot(session: Session, entity_id: int, before_scan: int) -> EntitySnapshot | None:
    return session.exec(
        select(EntitySnapshot)
        .where(EntitySnapshot.entity_id == entity_id, EntitySnapshot.scan_id < before_scan)
        .order_by(EntitySnapshot.scan_id.desc())
    ).first()


def _stale_candidates(
    session: Session, failed: set[str], scan_id: int
) -> tuple[list[tuple[str, CollectedEntity]], list[tuple[GlobalKey, GlobalKey, str]], dict]:
    """Entities and relations of failed sources as of their last successful scan.

    They take part in matching so that a candidate stays ambiguous and a match stays the same
    when only its source is down (issue #29). They get no new snapshot in this scan.
    """
    entities: list[tuple[str, CollectedEntity]] = []
    relations: list[tuple[GlobalKey, GlobalKey, str]] = []
    ids: dict[GlobalKey, int] = {}
    for source in sorted(failed):
        last = session.exec(
            select(Entity.last_seen_scan)
            .where(Entity.source == source, Entity.last_seen_scan < scan_id)
            .order_by(Entity.last_seen_scan.desc())
        ).first()
        if last is None:
            continue
        rows = session.exec(
            select(Entity, EntitySnapshot)
            .join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
            .where(Entity.source == source, EntitySnapshot.scan_id == last)
        ).all()
        keys: dict[int, GlobalKey] = {}
        for entity, snapshot in rows:
            key = (source, entity.kind, entity.external_id)
            ids[key] = entity.id
            keys[entity.id] = key
            entities.append(
                (
                    source,
                    CollectedEntity(
                        kind=entity.kind,
                        external_id=entity.external_id,
                        name=entity.name,
                        attributes=snapshot.attributes,
                    ),
                )
            )
        for r in session.exec(select(Relation).where(Relation.scan_id == last)):
            if r.from_id in keys and r.to_id in keys:
                relations.append((keys[r.from_id], keys[r.to_id], r.type))
    return entities, relations, ids


def error_text(exc: Exception) -> str:
    """Readable, masked error text. KeyError and empty messages keep their class name."""
    text = str(exc) or exc.__class__.__name__
    if isinstance(exc, KeyError):
        text = f"KeyError: {text}"
    return mask_url_credentials(text)


def run_scan(session: Session, sources: list[SourceConfig]) -> Scan:
    scan = Scan()
    session.add(scan)
    session.commit()
    session.refresh(scan)

    collected: list[tuple[str, CollectedEntity]] = []
    relations: list[tuple[GlobalKey, GlobalKey, str]] = []
    failed_sources: set[str] = set()
    for source in (s for s in sources if s.enabled):
        started = time.monotonic()
        try:
            result = get_collector(source.type).collect(source)
        except Exception as exc:  # one broken source must not stop the scan
            log.exception("Collector %s failed", source.name)
            error = error_text(exc)
            # The error list stays for display; ScanSource is what code reads.
            scan.errors = [*scan.errors, f"{source.name}: {error}"]
            failed_sources.add(source.name)
            session.add(
                ScanSource(
                    scan_id=scan.id,
                    source=source.name,
                    status="failed",
                    error=error,
                    seconds=round(time.monotonic() - started, 2),
                )
            )
            continue
        session.add(
            ScanSource(
                scan_id=scan.id,
                source=source.name,
                status="ok",
                entities=len(result.entities),
                seconds=round(time.monotonic() - started, 2),
            )
        )
        collected += [(source.name, e) for e in result.entities]
        relations += [
            ((source.name, *r.from_key), (source.name, *r.to_key), r.type) for r in result.relations
        ]
    stale, stale_relations, stale_ids = _stale_candidates(session, failed_sources, scan.id)
    relations += match([*collected, *stale], [*relations, *stale_relations])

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

    # Links between this scan's entities and those of a failed source are kept as well, so a
    # route does not vanish while its target's host is unreachable.
    known = {**stale_ids, **ids}
    for from_key, to_key, rel_type in dict.fromkeys(relations):  # dedupe, keep order
        if (from_key in ids or to_key in ids) and from_key in known and to_key in known:
            session.add(
                Relation(
                    scan_id=scan.id, from_id=known[from_key], to_id=known[to_key], type=rel_type
                )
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
    # The runbooks to fall back to change with each scan, not with each download (#129).
    refresh_runbook_snapshots(session)
    session.refresh(scan)
    return scan
