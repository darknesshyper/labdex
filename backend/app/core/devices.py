"""Devices without an API, entered by hand: router, switch, UPS, ... (issue #98).

A device is an entity without snapshots, so no scan can change or remove it. `Inventory` adds
the devices and their relations to what the latest scan saw; everything that reads an inventory
(topology, impact, export, runbooks, network) then has them.
"""

from __future__ import annotations

import ipaddress
import uuid
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import Row, delete, or_
from sqlmodel import Session, SQLModel, select

from app.core.kinds import Kind, Rel
from app.core.masking import mask_text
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
    except ValueError:
        valid = False
    if not valid or any(c.isspace() for c in text):
        raise ValueError("A link must start with http:// or https://")
    return mask_text(text)


def device_attributes(device: Device) -> dict[str, Any]:
    """What a snapshot would hold; the same keys as for scanned machines where there are any."""
    return {"device_type": device.device_type, "ips": device.ips, "links": device.links}


def all_devices(session: Session) -> list[tuple[Entity, dict[str, Any]]]:
    rows = session.exec(select(Entity, Device).join(Device, Device.entity_id == Entity.id))
    return [(entity, device_attributes(device)) for entity, device in rows]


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
    else points to its entity. SQLite can give the id to the next entity, which must not inherit
    any of it."""
    entity_id = device.entity_id
    session.expunge(device)
    for table in SQLModel.metadata.sorted_tables:
        columns = [fk.parent for fk in table.foreign_keys if fk.column.table.name == "entity"]
        if columns:
            session.exec(delete(table).where(or_(*(c == entity_id for c in columns))))
    session.exec(delete(Entity).where(Entity.id == entity_id))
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
