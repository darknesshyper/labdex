from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field
from sqlmodel import Session, func, select

from app.api import schemas
from app.config import ConfigError, NotifyConfig, settings
from app.core.analysis.compare import compare_scans
from app.core.analysis.compose import service_blocks
from app.core.analysis.devices import existing
from app.core.analysis.impact import dependents
from app.core.analysis.inventory import (
    GUEST_KINDS,
    HOST_KINDS,
    Inventory,
    Link,
    latest_attributes,
    latest_scan,
    latest_scan_id,
    relations_in,
)
from app.core.analysis.machines import machines
from app.core.analysis.network import _ip, network_overview
from app.core.analysis.notes import EMERGENCY_KEY, RunbookNotes, emergency_notes
from app.core.analysis.public import public_hosts
from app.core.analysis.rebuild_order import rebuild_order
from app.core.analysis.runbook import (
    build_runbook,
    export_runbooks,
    kept_runbooks,
    stored_tasks,
    summary,
)
from app.core.analysis.search import search
from app.core.analysis.security import security_findings
from app.core.analysis.tags import label_tags, own_tags, save_tags, tags_by_entity
from app.core.output.ansible import ansible_yaml
from app.core.output.csv_cells import csv_text
from app.core.output.export import build_export, export_zip, handbook_file
from app.core.output.netbox import netbox_zip
from app.core.output.notify import describe, test_targets
from app.core.output.rackula import build_layout, physical_hosts, rackula_zip
from app.core.pipeline import ScanRunning, run_pipeline
from app.core.scan.retention import storage_info
from app.core.scan.sources import source_status, test_source
from app.core.scan.updates import container_update, image_updates
from app.db import get_session
from app.kinds import Rel
from app.models import AcceptedHint, Change, Entity, Note, RunbookTask, Scan, Setting, now
from app.version import VERSION

router = APIRouter(prefix="/api")
SessionDep = Annotated[Session, Depends(get_session)]
# SQLite integers are 64-bit; larger numbers would end as a 500 instead of a 404.
MAX_ID = 2**63 - 1
EntityId = Annotated[int, Path(ge=1, le=MAX_ID)]
OptionalScanId = Annotated[int | None, Query(ge=1, le=MAX_ID)]


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


@router.get("/entities", response_model=list[schemas.EntityListItem])
def list_entities(session: SessionDep, kind: str | None = None) -> list[dict[str, Any]]:
    inv = Inventory(session)
    tags = tags_by_entity(session, inv.scan.id if inv.scan else None)
    return [
        {**e.model_dump(), "tags": tags.get(e.id, [])}
        for e in inv.by_kind_and_name()
        if not kind or e.kind == kind
    ]


def _impact(session: Session, rels: list[Link], entity_id: int) -> list[dict[str, Any]]:
    found = dependents(rels, entity_id)
    names = {
        e.id: e for e in session.exec(select(Entity).where(Entity.id.in_([d["id"] for d in found])))
    }
    return [
        {**d, "entity": {"id": e.id, "kind": e.kind, "name": e.name}}
        for d in found
        if (e := names.get(d["id"]))
    ]


@router.get("/search")
def search_entities(session: SessionDep, q: str = "", limit: int = 50) -> list[dict[str, Any]]:
    """Every entity of the latest scan whose name, attributes or note contain all words of q."""
    return search(session, latest_scan_id(session), q, max(1, min(limit, 200)))


@router.get("/entities/{entity_id}", response_model=schemas.EntityDetail)
def get_entity(entity_id: EntityId, session: SessionDep) -> dict[str, Any]:
    if not existing(session, [entity_id]):
        raise HTTPException(404, "Entity not found")
    entity = session.get(Entity, entity_id)
    note = session.get(Note, entity_id)
    changes = [
        {**c.model_dump(), "scan_started_at": started}
        for c, started in session.exec(
            select(Change, Scan.started_at)
            .join(Scan, Scan.id == Change.scan_id)
            .where(Change.entity_id == entity_id)
            .order_by(Change.scan_id.desc())
        )
    ]
    scan = latest_scan(session)
    latest = scan.id if scan else None
    relations = relations_in(session, scan)
    related = []
    for rel in relations:
        if entity_id not in (rel.from_id, rel.to_id):
            continue
        outgoing = rel.from_id == entity_id
        other = session.get(Entity, rel.to_id if outgoing else rel.from_id)
        watched = rel.type == Rel.MONITORS and not outgoing
        related.append(
            {
                "type": rel.type,
                "direction": "out" if outgoing else "in",
                "entity": {"id": other.id, "kind": other.kind, "name": other.name},
                "status": latest_attributes(session, other).get("monitor_status")
                if watched
                else None,
            }
        )
    attributes = latest_attributes(session, entity)
    return {
        "entity": entity,
        "impact": _impact(session, relations, entity_id),
        "attributes": attributes,
        "related": related,
        "compose_service": _compose_service(session, entity, attributes, related),
        "note": note.markdown if note else "",
        "tags": own_tags(session, entity_id),
        "label_tags": label_tags(attributes),
        "changes": changes,
        "findings": security_findings(session, entity_id),
        "public": [
            host
            for host in public_hosts(session)
            if any(target["id"] == entity_id for target in host["reaches"])
        ],
        "update": _update(session, entity, attributes) if entity.last_seen_scan == latest else None,
        "has_runbook": entity.kind in HOST_KINDS and Inventory(session).host(entity_id) is not None,
    }


def _update(session: Session, entity: Entity, attributes: dict[str, Any]) -> dict[str, Any] | None:
    try:
        sources = settings.load_sources()
    except ConfigError:  # the inventory and the sources page say what is wrong with it
        return None
    return container_update(session, entity, attributes, sources)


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
    files = latest_attributes(session, session.get(Entity, project["id"])).get("files", [])
    return {"project": project, "service": service, **service_blocks(files, service)}


@router.get("/topology")
def topology(session: SessionDep) -> dict[str, Any]:
    inv = Inventory(session)
    # Links to entities of a source that failed in this scan are kept for matching, but the
    # graph only draws what this scan saw.
    nodes, edges = inv.entities.values(), inv.shown_relations()
    scan_id = inv.scan.id if inv.scan else None
    tags = tags_by_entity(session, scan_id)
    return {
        "scan_id": scan_id,
        "nodes": [
            {
                "id": n.id,
                "kind": n.kind,
                "name": n.name,
                "source": n.source,
                "tags": tags.get(n.id, []),
            }
            for n in nodes
        ],
        "edges": [{"from": e.from_id, "to": e.to_id, "type": e.type} for e in edges],
    }


@router.get("/scans")
def list_scans(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    include: Annotated[list[Annotated[int, Field(ge=1, le=MAX_ID)]] | None, Query()] = None,
) -> list[dict[str, Any]]:
    """Newest scans first. ``include`` adds older scans (e.g. from a ?scan= link) at the end."""
    scans = list(session.exec(select(Scan).order_by(Scan.id.desc()).limit(limit)))
    missing = {*(include or [])} - {s.id for s in scans}
    scans += session.exec(select(Scan).where(Scan.id.in_(missing)).order_by(Scan.id.desc()))
    counts = dict(
        session.exec(
            select(Change.scan_id, func.count())
            .where(Change.scan_id.in_([s.id for s in scans]))
            .group_by(Change.scan_id)
        ).all()
    )
    return [{**s.model_dump(), "changes": counts.get(s.id, 0)} for s in scans]


class ScheduleIn(BaseModel):
    interval_hours: float


def _schedule_out(request: Request, session: Session) -> dict[str, Any]:
    schedule = request.app.state.schedule
    return {"interval_hours": schedule.interval(session), "next_run": schedule.next_run()}


@router.get("/schedule")
def get_schedule(request: Request, session: SessionDep) -> dict[str, Any]:
    return _schedule_out(request, session)


@router.put("/schedule")
def set_schedule(body: ScheduleIn, request: Request, session: SessionDep) -> dict[str, Any]:
    """0 turns scheduled scans off."""
    try:
        request.app.state.schedule.set_interval(session, body.interval_hours)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _schedule_out(request, session)


@router.get("/sources", response_model=list[schemas.SourceStatus])
def list_sources(session: SessionDep) -> list[dict[str, Any]]:
    """Configured sources with their last result (issue #73). Options are never returned."""
    try:
        sources = settings.load_sources()
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from None
    return source_status(session, sources)


@router.post("/sources/{name}/test", response_model=schemas.SourceTest)
def test_one_source(name: str) -> dict[str, Any]:
    """Run one source's collector now, without storing anything."""
    try:
        sources = settings.load_sources()
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from None
    source = next((s for s in sources if s.name == name), None)
    if source is None:
        raise HTTPException(404, "No such source")
    return test_source(source)


@router.get("/notifications")
def list_notifications() -> list[dict[str, Any]]:
    """Targets under `notify:` in config.yaml (issue #62). Addresses are never returned: for
    Discord and Slack they are the secret."""
    config = _notify_config()
    return [describe(t) for t in (config.targets if config else [])]


@router.post("/notifications/test")
def test_notifications() -> list[dict[str, Any]]:
    """Send a test message to every target and return them. `error` is null where it worked."""
    config = _notify_config()
    return test_targets(config) if config else []


def _notify_config() -> NotifyConfig | None:
    try:
        return settings.load_notify()
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/setup")
def setup() -> dict[str, Any]:
    """Whether config.yaml exists and can be read, for the first-run screen (issue #74)."""
    return settings.config_status()


@router.post("/scans")
def trigger_scan(session: SessionDep) -> Scan:
    try:
        sources = settings.load_sources()
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        return run_pipeline(session, sources)
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from None
    except ScanRunning as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/storage")
def storage(session: SessionDep) -> dict[str, Any]:
    """Size of the scan history, for the changes page (issue #72)."""
    info = storage_info(session, settings.data_dir / "labdex.db")
    return {**info, "keep_days": settings.keep_scans_days}


@router.get(
    "/export/rackula.zip",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_rackula(session: SessionDep, height: int | None = None) -> Response:
    """Physical hosts as a Rackula layout to open there (issue #15).

    The rack height comes from `?height=`, else `rack.height` in config.yaml, else 42.
    """
    if height is None:
        try:
            height = settings.load_rack().height
        except ConfigError as exc:
            raise HTTPException(422, str(exc)) from None
    if not 1 <= height <= 100:
        raise HTTPException(422, "height must be between 1 and 100")
    hosts = physical_hosts(session)
    if not hosts:
        raise HTTPException(404, "No physical hosts in the latest scan")
    return Response(
        rackula_zip(build_layout(hosts, height)),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="homelab.Rackula.zip"'},
    )


def _inventory_csv(session: Session) -> str:
    inv = Inventory(session)
    rows = [["name", "kind", "source", "status", "ip_addresses"]]
    for e in inv.by_kind_and_name():
        attrs = inv.attrs(e.id)
        ips: list[str] = []
        network_ips = (attrs.get("network") or {}).get("ips") or []
        for ip in [
            *(attrs.get("ips") or []),
            *network_ips,
            attrs.get("address"),
            (attrs.get("dhcp") or {}).get("ip"),
        ]:
            # `address` can be a host name (docker-01.lan); only real IPs belong here.
            valid = _ip(ip) if ip else None
            if valid and valid not in ips:
                ips.append(valid)
        status = attrs.get("status") or (attrs.get("runtime") or {}).get("state") or ""
        rows.append([e.name, e.kind, e.source, status, "; ".join(ips)])
    return csv_text(rows)


@router.get(
    "/export/inventory.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
def download_inventory_csv(session: SessionDep) -> Response:
    """The latest scan as CSV, one row per entry, for a spreadsheet (issue #182)."""
    return Response(
        # BOM so Excel opens non-ASCII names as UTF-8 instead of mangling them.
        "\ufeff" + _inventory_csv(session),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="labdex-inventory.csv"'},
    )


@router.get(
    "/export/ansible.yaml",
    response_class=Response,
    responses={200: {"content": {"application/yaml": {}}}},
)
def download_ansible(session: SessionDep) -> Response:
    """Nodes, VMs, LXCs and hosts as an Ansible inventory (issue #78)."""
    inv = Inventory(session)
    if not machines(inv):
        raise HTTPException(404, "No machines in the latest scan")
    return Response(
        ansible_yaml(inv),
        media_type="application/yaml",
        headers={"Content-Disposition": 'attachment; filename="labdex-ansible.yaml"'},
    )


@router.get(
    "/export/netbox.zip",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_netbox(session: SessionDep) -> Response:
    """Devices, VMs, addresses and services as CSV files to import in NetBox (issue #78)."""
    inv = Inventory(session)
    if not machines(inv):
        raise HTTPException(404, "No machines in the latest scan")
    return Response(
        netbox_zip(inv),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="labdex-netbox.zip"'},
    )


@router.get(
    "/export/handbook.html",
    response_class=Response,
    responses={200: {"content": {"text/html": {}}}},
)
def download_handbook(session: SessionDep) -> Response:
    """Every rebuild runbook in one self-contained HTML file for offline use (issue #97)."""
    html = handbook_file(session)
    if html is None:
        raise HTTPException(404, "No runbooks yet")
    return Response(
        html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="labdex-handbook.html"'},
    )


@router.get(
    "/export.zip", response_class=Response, responses={200: {"content": {"application/zip": {}}}}
)
def download_export(session: SessionDep) -> Response:
    """Markdown pages of the latest scan as a ZIP (issue #8)."""
    files = build_export(session)
    if not files:
        raise HTTPException(404, "No finished scan yet")
    return Response(
        export_zip(files),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="labdex-export.zip"'},
    )


@router.get("/changes")
def list_changes(
    session: SessionDep,
    scan_id: OptionalScanId = None,
    from_scan: Annotated[int | None, Query(alias="from", ge=1, le=MAX_ID)] = None,
    to_scan: Annotated[int | None, Query(alias="to", ge=1, le=MAX_ID)] = None,
) -> list[dict[str, Any]]:
    """What a scan changed compared with the one before (`scan_id`, default the latest), or
    everything that differs between two scans (`from`, and `to`, default the latest)."""
    if from_scan is not None:
        return _compare(session, from_scan, to_scan)
    if to_scan is not None:
        raise HTTPException(422, "'to' needs 'from'")
    scan_id = scan_id or latest_scan_id(session)
    rows = session.exec(select(Change, Entity).join(Entity).where(Change.scan_id == scan_id)).all()
    return [
        {"kind": c.kind, "diff": c.diff, "entity": {"id": e.id, "kind": e.kind, "name": e.name}}
        for c, e in rows
    ]


def _compare(session: Session, from_scan: int, to_scan: int | None) -> list[dict[str, Any]]:
    to_scan = to_scan or latest_scan_id(session)
    scans = [session.get(Scan, i) if i else None for i in (from_scan, to_scan)]
    if None in scans:
        raise HTTPException(404, "Scan not found")
    if any(s.status == "running" for s in scans):
        raise HTTPException(409, "The scan is still running")
    if from_scan > to_scan:
        raise HTTPException(422, "'from' must be the older scan")
    return compare_scans(session, *scans)


class NoteIn(BaseModel):
    markdown: str = Field(max_length=100_000)


@router.put("/entities/{entity_id}/note")
def save_note(entity_id: EntityId, body: NoteIn, session: SessionDep) -> Note:
    note = session.get(Note, entity_id) or Note(entity_id=entity_id)
    note.markdown = body.markdown
    note.updated_at = now()
    session.add(note)
    # Checked while no other request can write: a device may just have been deleted.
    session.flush()
    if not existing(session, [entity_id]):
        session.rollback()
        raise HTTPException(404, "Entity not found")
    session.commit()
    session.refresh(note)
    return note


class TagsIn(BaseModel):
    tags: list[Annotated[str, Field(max_length=50)]] = Field(max_length=20)


@router.put("/entities/{entity_id}/tags")
def set_tags(entity_id: EntityId, body: TagsIn, session: SessionDep) -> list[str]:
    """Replace the tags set by hand and return them. Tags from a container label stay."""
    save_tags(session, entity_id, body.tags)
    # Checked while no other request can write, see save_note.
    if not existing(session, [entity_id]):
        session.rollback()
        raise HTTPException(404, "Entity not found")
    session.commit()
    return own_tags(session, entity_id)


@router.get("/emergency", response_model=schemas.EmergencyNotes)
def get_emergency(session: SessionDep) -> dict[str, str]:
    return {"markdown": emergency_notes(session)}


@router.put("/emergency", response_model=schemas.EmergencyNotes)
def save_emergency(body: NoteIn, session: SessionDep) -> dict[str, str]:
    """The free page of the emergency handbook."""
    row = session.get(Setting, EMERGENCY_KEY) or Setting(key=EMERGENCY_KEY, value="")
    row.value = body.markdown
    session.add(row)
    session.commit()
    return {"markdown": row.value}


def _runbook(session: Session, host_id: int) -> dict[str, Any]:
    """The runbook of a host. For one that ran on a guest the latest scan could not see, it is
    the kept runbook of that guest, so `host` in the answer can be another one."""
    inv = Inventory(session)
    host = inv.host(host_id)
    if host is None or host.kind not in GUEST_KINDS:
        kept, covered = kept_runbooks(session, inv, settings.runbook_max_age_days)
        for book in kept:
            if book["host"]["id"] == covered.get(host_id, host_id):
                return book
    if host is None:
        raise HTTPException(404, "No runbook for this entity")
    return RunbookNotes(session, inv).add(build_runbook(inv, host, stored_tasks(session, host_id)))


@router.get("/runbooks", response_model=list[schemas.RunbookSummary])
def list_runbooks(session: SessionDep) -> list[dict[str, Any]]:
    inv = Inventory(session)
    kept, covered = kept_runbooks(session, inv, settings.runbook_max_age_days)
    books = [
        build_runbook(inv, host, stored_tasks(session, host.id))
        for host in inv.hosts()
        if host.id not in covered
    ]
    books += kept
    # The hosts that need the most work first.
    return sorted(
        (summary(book) for book in books), key=lambda s: (-s["open_tasks"], s["name"].lower())
    )


@router.get("/rebuild-order", response_model=list[schemas.RebuildStep])
def get_rebuild_order(session: SessionDep) -> list[dict[str, Any]]:
    """In which order to rebuild everything, as in the export: with the kept runbooks of hosts
    the latest scan could not read."""
    return rebuild_order(export_runbooks(session, settings.runbook_max_age_days))


@router.get("/runbooks/{host_id}", response_model=schemas.Runbook)
def get_runbook(host_id: EntityId, session: SessionDep) -> dict[str, Any]:
    return _runbook(session, host_id)


class TaskIn(BaseModel):
    key: str | None = Field(None, max_length=500)
    text: str | None = Field(None, max_length=2000)
    done: bool = False


@router.put("/runbooks/{host_id}/tasks", response_model=schemas.Runbook)
def save_task(host_id: EntityId, body: TaskIn, session: SessionDep) -> dict[str, Any]:
    """Tick a task, or add one of your own (no key, with text)."""
    book = _runbook(session, host_id)
    host_id = book["host"]["id"]
    if body.key is None:
        text = (body.text or "").strip()
        if not text:
            raise HTTPException(422, "A new task needs a text")
        # A random key, not the row id: SQLite reuses ids, and an old tab must not reach
        # a newer task through the key of a deleted one.
        row = RunbookTask(
            host_id=host_id, key=f"custom:{uuid.uuid4().hex}", text=text, done=body.done
        )
    else:
        if body.key not in {t["key"] for t in book["tasks"]}:
            raise HTTPException(404, "Task not found")
        row = session.exec(
            select(RunbookTask).where(RunbookTask.host_id == host_id, RunbookTask.key == body.key)
        ).first() or RunbookTask(host_id=host_id, key=body.key)
        row.done = body.done
        if body.key.startswith("custom:") and body.text is not None and body.text.strip():
            row.text = body.text.strip()
    row.updated_at = now()
    session.add(row)
    session.commit()
    return _runbook(session, host_id)


@router.delete("/runbooks/{host_id}/tasks", response_model=schemas.Runbook)
def delete_task(
    host_id: EntityId, key: Annotated[str, Query(max_length=500)], session: SessionDep
) -> dict[str, Any]:
    """Only tasks you added can be deleted; generated ones disappear with their cause."""
    host_id = _runbook(session, host_id)["host"]["id"]
    row = session.exec(
        select(RunbookTask).where(RunbookTask.host_id == host_id, RunbookTask.key == key)
    ).first()
    if row is None or not key.startswith("custom:"):
        raise HTTPException(404, "Task not found")
    session.delete(row)
    session.commit()
    return _runbook(session, host_id)


@router.get("/network", response_model=schemas.NetworkInfo)
def network(session: SessionDep) -> dict[str, Any]:
    return {
        **network_overview(session),
        "tags": tags_by_entity(session, latest_scan_id(session)),
    }


@router.get("/public", response_model=list[schemas.PublicHost])
def list_public(session: SessionDep) -> list[dict[str, Any]]:
    """What is reachable from the internet, as far as the sources say (issue #232)."""
    return public_hosts(session)


@router.get("/security", response_model=list[schemas.Finding])
def list_security(session: SessionDep) -> list[dict[str, Any]]:
    return security_findings(session)


def _finding(session: Session, entity_id: int, key: str) -> dict[str, Any]:
    for finding in security_findings(session, entity_id):
        if finding["key"] == key:
            return finding
    raise HTTPException(404, "The latest scan has no such hint")


class AcceptIn(BaseModel):
    key: str = Field(max_length=10_000)
    reason: str = Field("", max_length=1000)


@router.put("/entities/{entity_id}/accepted-hints", response_model=schemas.Finding)
def accept_hint(entity_id: EntityId, body: AcceptIn, session: SessionDep) -> dict[str, Any]:
    """Mark a security hint as on purpose, or change the reason."""
    _finding(session, entity_id, body.key)
    row = session.get(AcceptedHint, (entity_id, body.key)) or AcceptedHint(
        entity_id=entity_id, key=body.key
    )
    row.reason = body.reason.strip()
    session.add(row)
    session.commit()
    return _finding(session, entity_id, body.key)


@router.delete("/entities/{entity_id}/accepted-hints", response_model=schemas.Finding)
def undo_accept(
    entity_id: EntityId, key: Annotated[str, Query(max_length=10_000)], session: SessionDep
) -> dict[str, Any]:
    _finding(session, entity_id, key)
    if row := session.get(AcceptedHint, (entity_id, key)):
        session.delete(row)
        session.commit()
    return _finding(session, entity_id, key)


@router.get("/updates", response_model=schemas.ImageUpdates)
def list_updates(session: SessionDep) -> dict[str, Any]:
    """Containers and what the registries of their images have (issue #75), for the sources
    with `check_updates`."""
    try:
        sources = settings.load_sources()
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from None
    return image_updates(session, sources)
