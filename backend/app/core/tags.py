"""Tags to group entries by, such as "production" or "media" (issue #100).

They come from two places: set by hand in the UI, stored per entity and never touched by a
scan, or from the container label `labdex.tags`, read from what the scan recorded, so they
follow the label.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, delete, select

from app.models import EntitySnapshot, EntityTag


def parse_tags(values: Iterable[str]) -> list[str]:
    """Clean, sorted tags. Commas separate tags, and case does not matter: "Media" typed in
    the UI and "media" from a label are the same group."""
    parts = (" ".join(part.split()).lower() for value in values for part in value.split(","))
    return sorted({p for p in parts if p})


def own_tags(session: Session, entity_id: int) -> list[str]:
    """Tags set by hand."""
    return sorted(session.exec(select(EntityTag.tag).where(EntityTag.entity_id == entity_id)))


def label_tags(attributes: dict[str, Any]) -> list[str]:
    """Tags from the container's `labdex.tags` label."""
    return parse_tags([str((attributes.get("docs") or {}).get("tags") or "")])


def save_tags(session: Session, entity_id: int, tags: Iterable[str]) -> None:
    """Replace the tags set by hand. The caller commits."""
    session.exec(delete(EntityTag).where(EntityTag.entity_id == entity_id))
    session.add_all(EntityTag(entity_id=entity_id, tag=t) for t in parse_tags(tags))
    session.flush()


def tags_by_entity(session: Session, scan_id: int | None) -> dict[int, list[str]]:
    """Every tagged entity with its tags from both places."""
    # Only the label's value leaves the database: whole attributes are large.
    label = EntitySnapshot.attributes[("docs", "tags")].as_string()
    found = session.exec(
        select(EntitySnapshot.entity_id, label).where(
            EntitySnapshot.scan_id == scan_id, label.is_not(None)
        )
    ).all()
    tags: dict[int, list[str]] = defaultdict(list)
    for entity_id, tag in [*session.exec(select(EntityTag.entity_id, EntityTag.tag)), *found]:
        tags[entity_id].append(tag)
    return {entity_id: parsed for entity_id, t in tags.items() if (parsed := parse_tags(t))}
