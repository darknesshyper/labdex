"""Search across the latest scan and the devices entered by hand: names, every attribute (incl.
Compose and unit files) and notes (issue #64).

A homelab has hundreds of entities, not millions, so this walks the latest snapshots in
memory instead of keeping a full-text index in step with every scan. Secret values are masked
before they are stored; scans from before masking existed are masked again here, so a secret
can neither be found nor shown.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlmodel import Session, select

from app.core.analysis.devices import all_devices
from app.core.analysis.tags import tags_by_entity
from app.masking import MASK, SECRET_PATTERN, mask_text
from app.models import Entity, EntitySnapshot, Note

SNIPPET = 60  # characters of context on each side of a match
MAX_TERMS = 20
MAX_TERM = 100


def _masked(path: str, text: str) -> str:
    key = path.rsplit(".", 1)[-1].split("[", 1)[0]
    if SECRET_PATTERN.search(key) and not key.upper().endswith(("FILE", "PATH", "DIR")):
        return MASK
    return mask_text(text)


def _fields(value: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Every leaf of an attribute tree as (dotted path, text)."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _fields(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _fields(v, f"{path}[{i}]")
    elif value is not None and value != "":
        yield path, str(value)


def _snippet(text: str, term: str) -> str:
    at = max(0, text.lower().find(term))
    start, end = max(0, at - SNIPPET), min(len(text), at + len(term) + SNIPPET)
    part = " ".join(text[start:end].split())
    return ("…" if start else "") + part + ("…" if end < len(text) else "")


def search(session: Session, scan_id: int | None, query: str, limit: int = 50) -> list[dict]:
    """Entities whose name, attributes, tags or note contain every word of the query."""
    # Whole words only: cutting a long query by characters would drop or shorten words.
    terms = [t for t in query.lower().split() if t and len(t) <= MAX_TERM][:MAX_TERMS]
    if not terms:
        return []
    rows = [
        tuple(row)
        for row in session.exec(
            select(Entity, EntitySnapshot.attributes)
            .join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
            .where(EntitySnapshot.scan_id == scan_id)
        )
    ]
    rows += all_devices(session)
    # Only the ones set by hand: a label is part of the attributes already.
    tags = tags_by_entity(session, None)
    notes = {n.entity_id: n.markdown for n in session.exec(select(Note)) if n.markdown}

    def may_match(path: str, text: str) -> bool:
        """Masking is slow, so skip it where nothing can match. It only ever inserts MASK: a
        word without "*" that is in the masked text is in the original as well."""
        low = f"{path} {text}".lower()
        return any("*" in t or t in low for t in terms)

    hits = []
    for entity, attributes in rows:
        fields = [("name", entity.name)]
        # What is searched and shown below is always the masked text.
        fields += [
            (p, _masked(p, text)) for p, text in _fields(attributes or {}) if may_match(p, text)
        ]
        if note := notes.get(entity.id):
            fields.append(("note", note))
        if tagged := tags.get(entity.id):
            fields.append(("tags", ", ".join(tagged)))
        # Keys count too, so an env var name finds its container even when the value is masked.
        lowered = [(path, text, f"{path.lower()} {text.lower()}") for path, text in fields]
        if not all(any(t in low for _, _, low in lowered) for t in terms):
            continue
        name = entity.name.lower()
        score = sum(100 if name == t else 30 if t in name else 0 for t in terms)
        matches = []
        for path, text, low in lowered:
            found = [t for t in terms if t in low]
            if found and path != "name":
                in_text = [t for t in found if t in text.lower()]
                snippet = _snippet(text, in_text[0]) if in_text else _snippet(text, "")
                matches.append({"field": path, "text": snippet})
        score += min(len(matches), 10)
        hits.append(
            {
                "entity": {"id": entity.id, "kind": entity.kind, "name": entity.name},
                "score": score,
                "matches": matches[:3],
                "more": max(0, len(matches) - 3),
            }
        )
    hits.sort(key=lambda h: (-h["score"], h["entity"]["kind"], h["entity"]["name"].lower()))
    return hits[:limit]
