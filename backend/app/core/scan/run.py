"""Runs all collectors, stores snapshots and relations, and records what changed."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func
from sqlmodel import Session, select

from app.collectors import CollectResult, get_collector
from app.collectors.base import CollectedEntity
from app.config import SourceConfig
from app.core.analysis.diff import attributes_hash, diff_attributes
from app.core.analysis.runbook import refresh_runbook_snapshots
from app.core.scan.matcher import GlobalKey, match
from app.core.scan.renames import adopt_renamed_sources
from app.masking import mask_url_credentials
from app.models import Change, Entity, EntitySnapshot, Relation, Scan, ScanSource, now

log = logging.getLogger(__name__)

# Reading a source is mostly waiting for the network, so several are read at the same time.
PARALLEL_SOURCES = 8


def _latest_snapshots(session: Session, entities: Iterable[Entity]) -> dict[int, tuple[int, str]]:
    """Entity id -> id and hash of its latest snapshot.

    That snapshot is in the scan that last saw the entity. Looking there takes one query per such
    scan, nearly always only the previous one, no matter how many older scans are kept.
    """
    last_seen = {e.id: e.last_seen_scan for e in entities}
    latest: dict[int, tuple[int, str]] = {}
    for scan_id in set(last_seen.values()):
        rows = session.exec(
            select(EntitySnapshot.entity_id, EntitySnapshot.id, EntitySnapshot.hash).where(
                EntitySnapshot.scan_id == scan_id
            )
        )
        for entity_id, snapshot_id, digest in rows:
            if last_seen.get(entity_id) == scan_id:
                latest[entity_id] = (snapshot_id, digest)
    return latest


def drop_interrupted_scans(session: Session) -> None:
    """Forget scans that never finished because Labdex was stopped meanwhile. A scan stores its
    results at the end, so such a row has none; it would only look like a scan that still runs.
    Only call this while no scan runs."""
    for scan in session.exec(select(Scan).where(Scan.status == "running")):
        log.warning("Scan %s was interrupted and is dropped", scan.id)
        session.delete(scan)
    session.commit()


def _read_before(session: Session, scan_id: int) -> tuple[dict[str, int], set[str]]:
    """Source -> the last scan before this one that could read it, and the sources that were
    configured in the scan just before this one."""
    last_read = session.exec(
        select(ScanSource.source, func.max(ScanSource.scan_id))
        .where(ScanSource.status == "ok", ScanSource.scan_id < scan_id)
        .group_by(ScanSource.source)
    ).all()
    previous = select(func.max(Scan.id)).where(Scan.id < scan_id).scalar_subquery()
    configured = session.exec(select(ScanSource.source).where(ScanSource.scan_id == previous))
    return dict(last_read), set(configured)


def _removed_since(session: Session, scan_id: int) -> dict[int, int]:
    """Entity id -> the last scan before this one that recorded it as removed."""
    rows = session.exec(
        select(Change.entity_id, func.max(Change.scan_id))
        .where(Change.kind == "removed", Change.scan_id < scan_id)
        .group_by(Change.entity_id)
    )
    return dict(rows.all())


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


def _fill_unread(session: Session, collected: list[tuple[str, CollectedEntity]]) -> None:
    """Complete entities that a source could only name (`unread`) from their last snapshot."""
    for source, e in collected:
        if not e.unread:
            continue
        entity = session.exec(
            select(Entity).where(
                Entity.source == source,
                Entity.kind == e.kind,
                Entity.external_id == e.external_id,
            )
        ).first()
        if entity is not None:
            snapshot = session.exec(
                select(EntitySnapshot).where(
                    EntitySnapshot.entity_id == entity.id,
                    EntitySnapshot.scan_id == entity.last_seen_scan,
                )
            ).first()
            e.attributes = {**(snapshot.attributes if snapshot else {}), **e.attributes}
            e.name = e.name or entity.name
        e.name = e.name or e.external_id


def error_text(exc: Exception) -> str:
    """Readable, masked error text. KeyError and empty messages keep their class name."""
    text = str(exc) or exc.__class__.__name__
    if isinstance(exc, KeyError):
        text = f"KeyError: {text}"
    return mask_url_credentials(text)


def _read(source: SourceConfig) -> tuple[CollectResult | Exception, float]:
    """What the source returned, or why it could not be read, and how many seconds that took."""
    started = time.monotonic()
    outcome: CollectResult | Exception
    try:
        outcome = get_collector(source.type).collect(source)
    except Exception as exc:  # one broken source must not stop the scan
        log.exception("Collector %s failed", source.name)
        outcome = exc
    return outcome, round(time.monotonic() - started, 2)


def run_scan(session: Session, sources: list[SourceConfig]) -> Scan:
    drop_interrupted_scans(session)
    scan = Scan()
    session.add(scan)
    session.commit()
    session.refresh(scan)

    collected: list[tuple[str, CollectedEntity]] = []
    relations: list[tuple[GlobalKey, GlobalKey, str]] = []
    failed_sources: set[str] = set()
    enabled = [s for s in sources if s.enabled]
    with ThreadPoolExecutor(PARALLEL_SOURCES, thread_name_prefix="scan") as pool:
        outcomes = list(pool.map(_read, enabled))
    for source, (result, seconds) in zip(enabled, outcomes, strict=True):
        if isinstance(result, Exception):
            error = error_text(result)
            # The error list stays for display; ScanSource is what code reads.
            scan.errors = [*scan.errors, f"{source.name}: {error}"]
            failed_sources.add(source.name)
            session.add(
                ScanSource(
                    scan_id=scan.id,
                    source=source.name,
                    status="failed",
                    error=error,
                    seconds=seconds,
                )
            )
            continue
        session.add(
            ScanSource(
                scan_id=scan.id,
                source=source.name,
                status="ok",
                entities=len(result.entities),
                seconds=seconds,
            )
        )
        collected += [(source.name, e) for e in result.entities]
        relations += [
            ((source.name, *r.from_key), (source.name, *r.to_key), r.type) for r in result.relations
        ]
    # Before anything is looked up by source name.
    adopt_renamed_sources(session, {s.name for s in sources}, collected)
    _fill_unread(session, collected)
    stale, stale_relations, stale_ids = _stale_candidates(session, failed_sources, scan.id)
    relations += match([*collected, *stale], [*relations, *stale_relations])

    # Look everything up at once and write it in batches: a query per item takes longer with every
    # scan that is kept, and the database stays locked for that long.
    seen = {(source_name, c.kind, c.external_id): c for source_name, c in collected}
    entities = {
        (e.source, e.kind, e.external_id): e
        for e in session.exec(select(Entity).where(Entity.source.in_({key[0] for key in seen})))
    }
    last_read, configured_before = _read_before(session, scan.id)
    removed_in = _removed_since(session, scan.id)
    returned = {
        key
        for key in seen
        if key in entities
        and removed_in.get(entities[key].id, 0) > (entities[key].last_seen_scan or 0)
    }
    latest = _latest_snapshots(session, [entities[key] for key in seen if key in entities])
    for key, c in seen.items():
        if key not in entities:
            source_name, kind, external_id = key
            entities[key] = Entity(
                source=source_name,
                kind=kind,
                external_id=external_id,
                name=c.name,
                first_seen_scan=scan.id,
            )
            session.add(entities[key])
        entities[key].name = c.name
        entities[key].last_seen_scan = scan.id
    session.flush()  # gives new entities their id
    ids = {key: entities[key].id for key in seen}

    for key, c in seen.items():
        entity_id, digest = ids[key], attributes_hash(c.attributes)
        snapshot_id, before = latest.get(entity_id, (None, digest))
        if entities[key].first_seen_scan == scan.id or (key in returned and before == digest):
            session.add(Change(scan_id=scan.id, entity_id=entity_id, kind="added"))
        elif before != digest:
            previous = session.get(EntitySnapshot, snapshot_id)
            # Empty when only what counts as a reading changed since a hash was stored.
            if diff := diff_attributes(previous.attributes, c.attributes):
                session.add(
                    Change(scan_id=scan.id, entity_id=entity_id, kind="modified", diff=diff)
                )
        session.add(
            EntitySnapshot(
                entity_id=entity_id, scan_id=scan.id, attributes=c.attributes, hash=digest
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

    # Entities seen when their source was last read, but not now. A source that failed this time
    # is compared once it can be read again, otherwise a network hiccup would mark a whole host
    # as removed. The items of a source that is no longer configured go once, in the first scan
    # without it.
    configured = {s.name for s in enabled}
    for source_name, last in last_read.items():
        if source_name in failed_sources or source_name not in configured | configured_before:
            continue
        gone = select(Entity).where(Entity.source == source_name, Entity.last_seen_scan == last)
        for entity in session.exec(gone):
            if removed_in.get(entity.id, 0) > last:
                continue  # recorded when the source was taken out of the config
            session.add(Change(scan_id=scan.id, entity_id=entity.id, kind="removed"))

    scan.finished_at = now()
    scan.status = "ok" if not scan.errors else ("partial" if collected else "failed")
    session.add(scan)
    session.commit()
    # The runbooks to fall back to change with each scan, not with each download (#129).
    refresh_runbook_snapshots(session)
    session.refresh(scan)
    return scan
