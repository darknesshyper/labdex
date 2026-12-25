"""Devices without an API, entered by hand: router, switch, UPS, ... (issue #98).

A device is an entity without snapshots, so no scan can change or remove it. `Inventory` adds
the devices and their relations to what the latest scan saw; everything that reads an inventory
(topology, impact, export, runbooks, network) then has them.
"""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import Iterable
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import Row, delete, or_, update
from sqlmodel import Session, SQLModel, select

from app.core.kinds import Kind, Rel
from app.core.masking import mask_url
from app.models import Device, Entity, ManualRelation, now

SOURCE = "manual"
DEVICES_NOTE = (
    "Entered by hand. This host needs them for power, network or data, so check them first:"
)


class DeviceType(StrEnum):
    ROUTER = "router"
    SWITCH = "switch"
    ACCESS_POINT = "access_point"
    UPS = "ups"
    NAS = "nas"
    SMART_PLUG = "smart_plug"
    OTHER = "other"


class DeviceError(ValueError):
    """The input cannot be stored. The message says why."""


class EntryGone(LookupError):
    """One end of a new connection does not exist (any more)."""


def check_ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value.strip().strip("[]")))
    except ValueError:
        raise ValueError(f"{value.strip()!r} is not an IP address") from None


def check_link(value: str) -> str:
    """A web address without credentials: they are masked like everywhere else."""
    text = value.strip()
    try:
        parts = urlsplit(text)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname)
        parts.port  # noqa: B018 - raises for anything but a number, such as part of a password
    except ValueError:
        valid = False
    if not valid or any(c.isspace() for c in text):
        raise ValueError("A link must start with http:// or https://")
    return mask_url(text)


def device_attributes(device: Device) -> dict[str, Any]:
    """What a snapshot would hold; the same keys as for scanned machines where there are any."""
    return {"device_type": device.device_type, "ips": device.ips, "links": device.links}


def all_devices(session: Session) -> list[tuple[Entity, dict[str, Any]]]:
    rows = session.exec(select(Entity, Device).join(Device, Device.entity_id == Entity.id))
    return [(entity, device_attributes(device)) for entity, device in rows]


def existing(session: Session, ids: Iterable[int]) -> set[int]:
    """Which of these entities exist. A deleted device leaves an empty entity behind."""
    return set(
        session.exec(
            select(Entity.id).where(
                Entity.id.in_(ids),
                or_(Entity.kind != Kind.DEVICE.value, Entity.id.in_(select(Device.entity_id))),
            )
        )
    )


def manual_links(session: Session) -> list[Row[tuple[int, int, str]]]:
    return list(
        session.exec(
            select(ManualRelation.from_id, ManualRelation.to_id, ManualRelation.type).order_by(
                ManualRelation.id
            )
        )
    )


def save_device(
    session: Session,
    device: Device | None,
    name: str,
    device_type: str,
    ips: list[str],
    links: list[str],
) -> Device:
    """Create a device, or change `device`."""
    if device is None:
        entity = Entity(
            source=SOURCE, kind=Kind.DEVICE.value, external_id=uuid.uuid4().hex, name=""
        )
        session.add(entity)
        session.flush()
        device = Device(entity_id=entity.id, device_type=device_type)
    else:
        entity = session.get(Entity, device.entity_id)
    entity.name = name
    device.device_type = device_type
    device.ips = list(dict.fromkeys(ips))
    device.links = list(dict.fromkeys(links))
    device.updated_at = now()
    session.add_all([entity, device])
    session.commit()
    return device


def delete_device(session: Session, device: Device) -> None:
    """Remove the device with everything that hangs on it: its note, its relations and whatever
    else points to its entity. The entity itself stays, without a name: SQLite would give its id
    to the next one, and a device page still open in an old tab would then change that one."""
    entity_id = device.entity_id
    session.expunge(device)
    for table in SQLModel.metadata.sorted_tables:
        columns = [fk.parent for fk in table.foreign_keys if fk.column.table.name == "entity"]
        if columns:
            session.exec(delete(table).where(or_(*(c == entity_id for c in columns))))
    session.exec(update(Entity).where(Entity.id == entity_id).values(name=""))
    session.commit()


def add_relation(session: Session, from_id: int, to_id: int, rel: Rel) -> None:
    if from_id == to_id:
        raise DeviceError("A device cannot be connected to itself")
    same = select(ManualRelation).where(
        ManualRelation.from_id == from_id,
        ManualRelation.to_id == to_id,
        ManualRelation.type == rel.value,
    )
    if session.exec(same).first():
        raise DeviceError("This connection exists already")
    session.add(ManualRelation(from_id=from_id, to_id=to_id, type=rel.value))
    # From here on no other request can write: an end that exists now cannot be deleted before
    # the commit, and deleting it afterwards removes this row too.
    session.flush()
    if len(existing(session, (from_id, to_id))) < 2:
        session.rollback()
        raise EntryGone("Entity not found")
    session.commit()


def relations_of(session: Session, entity_id: int) -> list[dict[str, Any]]:
    """The device's relations by hand, also those to entries the latest scan did not see."""
    rows = session.exec(
        select(ManualRelation)
        .where(or_(ManualRelation.from_id == entity_id, ManualRelation.to_id == entity_id))
        .order_by(ManualRelation.id)
    ).all()
    result = []
    for r in rows:
        outgoing = r.from_id == entity_id
        other = session.get(Entity, r.to_id if outgoing else r.from_id)
        result.append(
            {
                "id": r.id,
                "type": r.type,
                "direction": "out" if outgoing else "in",
                "entity": {"id": other.id, "kind": other.kind, "name": other.name},
            }
        )
    return result
