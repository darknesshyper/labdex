"""Devices without an API, entered by hand (issue #98). See app/core/devices.py."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from sqlmodel import Session

from app.api import schemas
from app.api.routes import MAX_ID, EntityId, SessionDep
from app.core.devices import (
    DeviceError,
    DeviceType,
    EntryGone,
    add_relation,
    check_ip,
    check_link,
    delete_device,
    device_attributes,
    relations_of,
    save_device,
)
from app.core.kinds import Rel
from app.models import Device, Entity, ManualRelation

router = APIRouter(prefix="/api/devices")


def _one_line(value: str) -> str:
    return " ".join(value.split())


Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_one_line),
]
Ip = Annotated[str, Field(max_length=100), AfterValidator(check_ip)]
Link = Annotated[str, Field(max_length=1000), AfterValidator(check_link)]


class DeviceIn(BaseModel):
    name: Name
    device_type: DeviceType
    ips: list[Ip] = Field([], max_length=50)
    links: list[Link] = Field([], max_length=50)


class DeviceRelationIn(BaseModel):
    """`out`: the device needs the entry; `in`: the entry needs the device."""

    type: Literal["runs_on", "depends_on", "connected_to"]
    direction: Literal["in", "out"]
    entity_id: int = Field(ge=1, le=MAX_ID)


def _device(session: Session, entity_id: int) -> Device:
    device = session.get(Device, entity_id)
    if device is None:
        raise HTTPException(404, "Device not found")
    return device


def _out(session: Session, device: Device) -> dict[str, Any]:
    entity = session.get(Entity, device.entity_id)
    return {
        "id": entity.id,
        "name": entity.name,
        **device_attributes(device),
        "relations": relations_of(session, entity.id),
    }


@router.post("", response_model=schemas.DeviceOut, status_code=201)
def create_device(body: DeviceIn, session: SessionDep) -> dict[str, Any]:
    return _out(session, save_device(session, None, **body.model_dump(mode="json")))


@router.get("/{entity_id}", response_model=schemas.DeviceOut)
def get_device(entity_id: EntityId, session: SessionDep) -> dict[str, Any]:
    return _out(session, _device(session, entity_id))


@router.put("/{entity_id}", response_model=schemas.DeviceOut)
def update_device(entity_id: EntityId, body: DeviceIn, session: SessionDep) -> dict[str, Any]:
    device = _device(session, entity_id)
    return _out(session, save_device(session, device, **body.model_dump(mode="json")))


@router.delete("/{entity_id}")
def remove_device(entity_id: EntityId, session: SessionDep) -> dict[str, bool]:
    """Delete the device with its note and connections."""
    delete_device(session, _device(session, entity_id))
    return {"ok": True}


@router.post("/{entity_id}/relations", response_model=schemas.DeviceOut, status_code=201)
def create_relation(
    entity_id: EntityId, body: DeviceRelationIn, session: SessionDep
) -> dict[str, Any]:
    device = _device(session, entity_id)
    ends = (entity_id, body.entity_id)
    try:
        add_relation(session, *(ends if body.direction == "out" else ends[::-1]), Rel(body.type))
    except EntryGone as exc:
        raise HTTPException(404, str(exc)) from None
    except DeviceError as exc:
        raise HTTPException(422, str(exc)) from None
    return _out(session, device)


@router.delete("/{entity_id}/relations/{relation_id}", response_model=schemas.DeviceOut)
def remove_relation(
    entity_id: EntityId,
    relation_id: Annotated[int, Path(ge=1, le=MAX_ID)],
    session: SessionDep,
) -> dict[str, Any]:
    device = _device(session, entity_id)
    row = session.get(ManualRelation, relation_id)
    if row is None or entity_id not in (row.from_id, row.to_id):
        raise HTTPException(404, "Connection not found")
    session.delete(row)
    session.commit()
    return _out(session, device)
