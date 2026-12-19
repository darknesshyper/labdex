"""Status of each configured source and a connection test (issue #73).

Nothing from a source's options is ever returned: they hold tokens and passwords."""

from __future__ import annotations

import re
import time
from typing import Any

from sqlmodel import Session, func, select

from app.collectors import get_collector
from app.config import SourceConfig
from app.core.scan import LAST_OK_PREFIX, error_text
from app.models import Entity, Scan, Setting

# First match wins. The codes are translated in the UI (sources.hint.*).
_HINTS: list[tuple[str, re.Pattern[str]]] = [
    ("unknown_type", re.compile(r"Unknown source type")),
    ("missing_option", re.compile(r"^KeyError\b|KeyError: '")),
    ("ssh_host_key", re.compile(r"BadHostKey|host key|not found in known_hosts", re.IGNORECASE)),
    ("ssh_auth", re.compile(r"AuthenticationException|Authentication failed", re.IGNORECASE)),
    ("auth", re.compile(r"\b(401|403)\b|Unauthorized|Forbidden|permission", re.IGNORECASE)),
    ("tls", re.compile(r"CERTIFICATE_VERIFY_FAILED|SSLError|certificate", re.IGNORECASE)),
    (
        "dns",
        re.compile(r"Name or service not known|nodename nor servname|getaddrinfo", re.IGNORECASE),
    ),
    ("refused", re.compile(r"Connection refused|Errno 111", re.IGNORECASE)),
    ("timeout", re.compile(r"timed out|Timeout", re.IGNORECASE)),
    ("not_found", re.compile(r"\b404\b|Not Found|No such file", re.IGNORECASE)),
]


def hint_for(error: str) -> str | None:
    for code, pattern in _HINTS:
        if pattern.search(error):
            return code
    return None


def source_status(session: Session, sources: list[SourceConfig]) -> list[dict[str, Any]]:
    # A scan in progress has no result yet: report the last finished one.
    latest = session.exec(
        select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
    ).first()
    rows = []
    for source in sources:
        marked = session.get(Setting, LAST_OK_PREFIX + source.name)
        seen = session.exec(
            select(func.max(Entity.last_seen_scan)).where(Entity.source == source.name)
        ).one()
        # A source that returned nothing has no entities, so the marker counts too.
        last_ok = max(int(marked.value) if marked else 0, seen or 0) or None
        last_ok_scan = session.get(Scan, last_ok) if last_ok else None
        entities = (
            session.exec(
                select(func.count())
                .select_from(Entity)
                .where(Entity.source == source.name, Entity.last_seen_scan == last_ok)
            ).one()
            if last_ok
            else 0
        )
        prefix = f"{source.name}: "
        error = next(
            (e[len(prefix) :] for e in (latest.errors if latest else []) if e.startswith(prefix)),
            None,
        )
        if error == "":
            error = "Unknown error"
        if not source.enabled:
            state = "disabled"
        elif error is not None:
            state = "error"
        elif latest and last_ok == latest.id:
            state = "ok"
        else:
            state = "unknown"  # not scanned since it was added
        rows.append(
            {
                "name": source.name,
                "type": source.type,
                "enabled": source.enabled,
                "state": state,
                "last_success": last_ok_scan.started_at if last_ok_scan else None,
                "entities": entities,
                "error": error,
                "error_scan": latest.id if latest and error is not None else None,
                "hint": hint_for(error) if error else None,
            }
        )
    return rows


def test_source(source: SourceConfig) -> dict[str, Any]:
    """Run one collector without storing anything."""
    started = time.monotonic()
    try:
        result = get_collector(source.type).collect(source)
    except Exception as exc:  # noqa: BLE001 - reported to the user
        error = error_text(exc)
        return {"ok": False, "error": error, "hint": hint_for(error), "seconds": _since(started)}
    kinds: dict[str, int] = {}
    for e in result.entities:
        kinds[e.kind] = kinds.get(e.kind, 0) + 1
    return {
        "ok": True,
        "entities": len(result.entities),
        "relations": len(result.relations),
        "kinds": kinds,
        "seconds": _since(started),
    }


def _since(started: float) -> float:
    return round(time.monotonic() - started, 2)
