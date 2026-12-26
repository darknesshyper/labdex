"""Keep the scan history from growing forever (issue #72).

Every scan stores a snapshot of every entity it saw, plus its relations and changes. Old
scans are deleted with all of that, except the ones something still needs:

- the newest ``keep_min`` scans, whatever their age;
- the scan in which an entity was last seen, so removed entities keep their last state and a
  failed source can still be matched from its last successful scan (``_stale_candidates``);
- scans a kept runbook was built from.

Entities, notes and runbook tasks are never deleted.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, func
from sqlmodel import Session, select

from app.models import (
    Change,
    Entity,
    EntitySnapshot,
    Relation,
    RunbookSnapshot,
    Scan,
    ScanSource,
    now,
)

log = logging.getLogger("labdex.retention")
VACUUM_AFTER = 20  # deleted scans


def protected_scans(session: Session, keep_min: int) -> set[int]:
    newest = session.exec(select(Scan.id).order_by(Scan.id.desc()).limit(max(keep_min, 1)))
    last_seen = session.exec(
        select(Entity.last_seen_scan).where(Entity.last_seen_scan.is_not(None)).distinct()
    )
    kept_books = session.exec(select(RunbookSnapshot.scan_id).distinct())
    # The last scan that read each source: the sources page shows when that was.
    last_read = session.exec(
        select(func.max(ScanSource.scan_id))
        .where(ScanSource.status == "ok")
        .group_by(ScanSource.source)
    )
    return {*newest, *last_seen, *kept_books, *last_read}


def prune_scans(session: Session, keep_days: int, keep_min: int) -> int:
    """Delete scans older than ``keep_days`` that nothing needs. ``keep_days`` 0 keeps all.
    Returns the number of deleted scans."""
    if keep_days <= 0:
        return 0
    cutoff = now() - timedelta(days=keep_days)
    keep = protected_scans(session, keep_min)
    old = [
        s
        for s in session.exec(select(Scan.id).where(Scan.started_at < cutoff)).all()
        if s not in keep
    ]
    for chunk in (old[i : i + 500] for i in range(0, len(old), 500)):
        for table in (EntitySnapshot, Relation, Change, ScanSource):
            session.exec(delete(table).where(table.scan_id.in_(chunk)))
        session.exec(delete(Scan).where(Scan.id.in_(chunk)))
    session.commit()
    if old:
        log.info("Deleted %d scans older than %d days", len(old), keep_days)
    if len(old) >= VACUUM_AFTER:
        # Deleted rows only become free pages; VACUUM gives the space back to the disk.
        with session.get_bind().connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.exec_driver_sql("VACUUM")
    return len(old)


def storage_info(session: Session, db_path: Path) -> dict:
    oldest = session.exec(select(func.min(Scan.started_at))).one()
    return {
        "scans": session.exec(select(func.count()).select_from(Scan)).one(),
        "oldest_scan": oldest,
        "database_bytes": db_path.stat().st_size if db_path.exists() else None,
    }
