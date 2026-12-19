"""What each scan got from each source (#131), read from the ScanSource table."""

from __future__ import annotations

from sqlmodel import Session, func, select

from app.models import Scan, ScanSource


def failed_sources(session: Session, scan: Scan | None) -> set[str]:
    """Names of the sources a scan could not read (#131)."""
    if scan is None or scan.status == "ok":
        return set()
    return set(
        session.exec(
            select(ScanSource.source).where(
                ScanSource.scan_id == scan.id, ScanSource.status == "failed"
            )
        )
    )


def source_error(session: Session, scan: Scan | None, name: str) -> str | None:
    """The error of one source in a scan, or None if it was read (or not part of the scan)."""
    if scan is None:
        return None
    row = session.exec(
        select(ScanSource).where(ScanSource.scan_id == scan.id, ScanSource.source == name)
    ).first()
    if row is None or row.status != "failed":
        return None
    return row.error or "Unknown error"


def last_read(session: Session, name: str) -> int | None:
    """The newest scan in which the source was read, also if it returned nothing."""
    return session.exec(
        select(func.max(ScanSource.scan_id)).where(
            ScanSource.source == name, ScanSource.status == "ok"
        )
    ).one()
