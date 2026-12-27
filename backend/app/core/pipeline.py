"""One scan run: collect, export, notify, look for image updates, prune old scans (issue #128).

Manual and scheduled scans both go through `run_pipeline`. Only one runs at a time: two
overlapping scans would each compare with "the previous scan" and could record items as
removed that are still there.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlmodel import Session

from app.config import SourceConfig, settings
from app.core.output.export import export_after_scan
from app.core.output.notify import notify_after_scan
from app.core.scan.retention import prune_scans
from app.core.scan.run import run_scan
from app.core.scan.updates import check_after_scan
from app.models import Scan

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


def run_pipeline(session: Session, sources: list[SourceConfig]) -> Scan:
    """Scan, then export, notify and prune. Raises ScanRunning instead of waiting for another scan."""
    with no_scan():
        scan = run_scan(session, sources)
        export_after_scan(session, settings.load_export)
        notify_after_scan(session, scan, settings.load_notify)
        check_after_scan(session, sources)
        prune_scans(session, settings.keep_scans_days, settings.keep_scans_min)
        session.refresh(scan)  # the commits above expired it; unloaded it serializes as {}
        return scan
