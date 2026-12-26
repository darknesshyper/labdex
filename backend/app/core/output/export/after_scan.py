"""Writing the export after every scan (export.dir in config.yaml)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from sqlmodel import Session

from app.config import ExportConfig
from app.core.analysis.inventory import latest_scan
from app.core.output.export.git import git_publish
from app.core.output.export.render import build_export
from app.core.output.export.write import write_export

log = logging.getLogger("labdex.export")


def export_after_scan(session: Session, load_config: Callable[[], ExportConfig | None]) -> None:
    """Called after every scan. Failures, including a broken `export:` section in the config,
    are logged and never raised: the scan has already been saved and must stay usable."""
    try:
        config = load_config()
    except Exception:
        log.exception("Could not read the export settings")
        return
    if config is None or config.dir is None:
        return
    # Manual and scheduled scans run in different threads; one export at a time keeps the
    # folder and its Git history consistent.
    with _export_lock:
        _export(session, config)


_export_lock = threading.Lock()


def _export(session: Session, config: ExportConfig) -> None:
    try:
        scan = latest_scan(session)
        if scan is None or scan.status == "failed":
            return  # nothing was observed; keep the published documentation as it is
        files = build_export(session)
        # After a partial scan, pages of sources that failed are kept rather than retired:
        # not seeing something is not the same as it being gone.
        touched = write_export(files, config.dir, remove_stale=scan.status == "ok")
        if config.git.commit:
            result = git_publish(config.dir, touched, config.git.message, config.git.push)
            log.info("Export to %s: %s", config.dir, result)
    except Exception:
        log.exception("Export to %s failed", config.dir)
