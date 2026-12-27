"""Labdex's own state for Prometheus (issue #92), in the text exposition format.

Everything is read from the database at scrape time, so the numbers survive a restart. Source
errors are only counted here, not quoted: their text belongs on the sources page.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlmodel import Session, func, select

from app.core.analysis.inventory import latest_scan
from app.core.pipeline import scan_running
from app.models import Entity, EntitySnapshot, Scan, ScanSource
from app.version import VERSION

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
STATUSES = ("ok", "partial", "failed")

Sample = tuple[dict[str, str], float]


def _escape(value: str) -> str:
    return value.replace("\\", r"\\").replace('"', r"\"").replace("\n", r"\n")


def _family(name: str, text: str, samples: list[Sample]) -> list[str]:
    lines = [f"# HELP labdex_{name} {text}", f"# TYPE labdex_{name} gauge"]
    for labels, value in samples:
        inner = ",".join(f'{k}="{_escape(v)}"' for k, v in labels.items())
        lines.append(f"labdex_{name}{{{inner}}} {value}" if inner else f"labdex_{name} {value}")
    return lines


def _seconds(value: datetime) -> float:
    # SQLite gives naive datetimes back; they are UTC.
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).timestamp()


def render_metrics(session: Session, db_path: Path) -> str:
    families = [
        ("build_info", "Version of Labdex.", [({"version": VERSION}, 1)]),
        ("scan_running", "1 while a scan runs.", [({}, int(scan_running()))]),
        (
            "scans_stored",
            "Scans in the history.",
            [({}, session.exec(select(func.count()).select_from(Scan)).one())],
        ),
    ]
    if db_path.exists():
        size = db_path.stat().st_size
        families.append(("database_size_bytes", "Size of the database file.", [({}, size)]))
    scan = latest_scan(session)
    if scan is not None:
        families += _scan_families(session, scan)
    return "\n".join(line for f in families for line in _family(*f)) + "\n"


def _scan_families(session: Session, scan: Scan) -> list[tuple[str, str, list[Sample]]]:
    """The latest finished scan. Without one these metrics are absent, not zero."""
    out: list[tuple[str, str, list[Sample]]] = []
    if scan.finished_at is not None:
        end, start = _seconds(scan.finished_at), _seconds(scan.started_at)
        out += [
            ("last_scan_timestamp_seconds", "When the last scan finished.", [({}, end)]),
            (
                "last_scan_duration_seconds",
                "How long the last scan took.",
                [({}, round(end - start, 3))],
            ),
        ]
    out.append(
        (
            "last_scan_status",
            "1 for the result of the last scan, 0 for the others.",
            [({"status": s}, int(scan.status == s)) for s in STATUSES],
        )
    )
    rows = session.exec(
        select(ScanSource).where(ScanSource.scan_id == scan.id).order_by(ScanSource.source)
    ).all()
    finished = dict(
        session.exec(
            select(ScanSource.source, func.max(Scan.finished_at))
            .join(Scan, Scan.id == ScanSource.scan_id)
            .where(ScanSource.status == "ok")
            .group_by(ScanSource.source)
        ).all()
    )
    out += [
        (
            "source_up",
            "1 if the last scan could read the source, 0 if it failed.",
            [({"source": r.source}, int(r.status == "ok")) for r in rows],
        ),
        (
            "source_duration_seconds",
            "How long the last scan took to read the source.",
            [({"source": r.source}, r.seconds) for r in rows if r.seconds is not None],
        ),
        (
            "source_last_success_timestamp_seconds",
            "When the last scan that could read the source finished.",
            [({"source": r.source}, _seconds(t)) for r in rows if (t := finished.get(r.source))],
        ),
        (
            "entities",
            "Entries in the last scan, by kind.",
            [
                ({"kind": kind}, count)
                for kind, count in session.exec(
                    select(Entity.kind, func.count())
                    .join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
                    .where(EntitySnapshot.scan_id == scan.id)
                    .group_by(Entity.kind)
                    .order_by(Entity.kind)
                )
            ],
        ),
    ]
    return out
