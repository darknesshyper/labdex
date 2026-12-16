from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.config import settings
from app.core.compose import service_blocks
from app.core.scan import run_scan
from app.db import get_session
from app.models import Change, Entity, EntitySnapshot, Note, Relation, Scan, now

router = APIRouter(prefix="/api")
SessionDep = Annotated[Session, Depends(get_session)]


def _latest_scan_id(session: Session) -> int | None:
    return session.exec(
        select(Scan.id).where(Scan.status != "running").order_by(Scan.id.desc())
    ).first()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/entities")
def list_entities(session: SessionDep, kind: str | None = None) -> list[Entity]:
    latest = _latest_scan_id(session)
    query = select(Entity).where(Entity.last_seen_scan == latest)
    if kind:
        query = query.where(Entity.kind == kind)
    return list(session.exec(query.order_by(Entity.kind, Entity.name)))


@router.get("/entities/{entity_id}")
def get_entity(entity_id: int, session: SessionDep) -> dict[str, Any]:
    entity = session.get(Entity, entity_id)
    if not entity:
        raise HTTPException(404, "Entity not found")
    snapshot = session.exec(
        select(EntitySnapshot)
        .where(EntitySnapshot.entity_id == entity_id)
        .order_by(EntitySnapshot.scan_id.desc())
    ).first()
    note = session.get(Note, entity_id)
    changes = session.exec(
        select(Change).where(Change.entity_id == entity_id).order_by(Change.scan_id.desc())
    ).all()
    latest = _latest_scan_id(session)
    related = []
    for rel in session.exec(
        select(Relation).where(
            Relation.scan_id == latest,
            (Relation.from_id == entity_id) | (Relation.to_id == entity_id),
        )
    ):
        outgoing = rel.from_id == entity_id
        other = session.get(Entity, rel.to_id if outgoing else rel.from_id)
        related.append(
            {
                "type": rel.type,
                "direction": "out" if outgoing else "in",
                "entity": {"id": other.id, "kind": other.kind, "name": other.name},
            }
        )
    attributes = snapshot.attributes if snapshot else {}
    return {
        "entity": entity,
        "attributes": attributes,
        "related": related,
        "compose_service": _compose_service(session, entity, attributes, related),
        "note": note.markdown if note else "",
        "changes": changes,
    }


def _compose_service(
    session: Session, entity: Entity, attributes: dict[str, Any], related: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """For a container: its service's block from the Compose project's files (issue #3)."""
    service = (attributes.get("compose") or {}).get("service")
    if entity.kind != "container" or not service:
        return None
    project = next(
        (
            r["entity"]
            for r in related
            if r["type"] == "member_of" and r["entity"]["kind"] == "compose_project"
        ),
        None,
    )
    if project is None:
        return None
    snapshot = session.exec(
        select(EntitySnapshot)
        .where(EntitySnapshot.entity_id == project["id"])
        .order_by(EntitySnapshot.scan_id.desc())
    ).first()
    files = snapshot.attributes.get("files", []) if snapshot else []
    return {"project": project, "service": service, **service_blocks(files, service)}


@router.get("/topology")
def topology(session: SessionDep) -> dict[str, Any]:
    latest = _latest_scan_id(session)
    nodes = session.exec(select(Entity).where(Entity.last_seen_scan == latest)).all()
    edges = session.exec(select(Relation).where(Relation.scan_id == latest)).all()
    return {
        "scan_id": latest,
        "nodes": [{"id": n.id, "kind": n.kind, "name": n.name, "source": n.source} for n in nodes],
        "edges": [{"from": e.from_id, "to": e.to_id, "type": e.type} for e in edges],
    }


@router.get("/scans")
def list_scans(session: SessionDep) -> list[Scan]:
    return list(session.exec(select(Scan).order_by(Scan.id.desc()).limit(50)))


@router.post("/scans")
def trigger_scan(session: SessionDep) -> Scan:
    return run_scan(session, settings.load_sources())


@router.get("/changes")
def list_changes(session: SessionDep, scan_id: int | None = None):
    scan_id = scan_id or _latest_scan_id(session)
    rows = session.exec(select(Change, Entity).join(Entity).where(Change.scan_id == scan_id)).all()
    return [
        {"kind": c.kind, "diff": c.diff, "entity": {"id": e.id, "kind": e.kind, "name": e.name}}
        for c, e in rows
    ]


class NoteIn(BaseModel):
    markdown: str


@router.put("/entities/{entity_id}/note")
def save_note(entity_id: int, body: NoteIn, session: SessionDep) -> Note:
    if not session.get(Entity, entity_id):
        raise HTTPException(404, "Entity not found")
    note = session.get(Note, entity_id) or Note(entity_id=entity_id)
    note.markdown = body.markdown
    note.updated_at = now()
    session.add(note)
    session.commit()
    session.refresh(note)
    return note
