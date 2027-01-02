"""One scan run: collect, export, notify, look for image updates, prune old scans (issue #128).

Manual and scheduled scans both go through `run_pipeline`. Only one runs at a time: two
overlapping scans would each compare with "the previous scan" and could record items as
removed that are still there.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlmodel import Session, func, select

from app.config import ConfigError, SourceConfig, settings
from app.core.output.export import export_after_scan
from app.core.output.notify import notify_after_scan
from app.core.scan.retention import prune_scans
from app.core.scan.run import run_scan
from app.core.scan.updates import check_after_scan
from app.models import Scan, ScanSource

_lock = threading.Lock()


class ScanRunning(RuntimeError):
    """Another scan is still running."""


def scan_running() -> bool:
    return _lock.locked()


@contextmanager
def no_scan() -> Iterator[None]:
    """Keep scans from running meanwhile. Raises ScanRunning if one already does."""
    if not _lock.acquire(blocking=False):
        raise ScanRunning("A scan is already running")
    try:
        yield
    finally:
        _lock.release()


def _check_config_file(session: Session, sources: list[SourceConfig]) -> None:
    """Without config.yaml there are no sources. That is normal before the first setup, but later
    the file is missing by mistake, such as a folder that is not mounted. A scan would then
    record the whole homelab as removed."""
    if sources or settings.config_file.exists():
        return
    # A scan cut off by a restart has not recorded its sources.
    last_scan = select(func.max(Scan.id)).where(Scan.status != "running").scalar_subquery()
    last_sources = session.exec(select(ScanSource.source).where(ScanSource.scan_id == last_scan))
    if set(last_sources) - {"demo"}:  # the demo needs no file, and turning it off is fine
        raise ConfigError(
            f"{settings.config_file}: not found, but the last scan had sources. Nothing was "
            "scanned. Restore the file, or create it with an empty list: sources: []"
        )


def run_pipeline(session: Session, sources: list[SourceConfig]) -> Scan:
    """Scan, then export, notify and prune. Raises ScanRunning instead of waiting for another
    scan, and ConfigError if config.yaml has gone missing."""
    _check_config_file(session, sources)
    with no_scan():
        scan = run_scan(session, sources)
        export_after_scan(session, settings.load_export)
        notify_after_scan(session, scan, settings.load_notify)
        check_after_scan(session, sources)
        prune_scans(session, settings.keep_scans_days, settings.keep_scans_min)
        session.refresh(scan)  # the commits above expired it; unloaded it serializes as {}
        return scan
