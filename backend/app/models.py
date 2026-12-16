"""Database tables. Everything is an entity with relations; each scan stores snapshots."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(UTC)


class Scan(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=now)
    finished_at: datetime | None = None
    status: str = "running"  # running | ok | partial | failed
    errors: list[str] = Field(default_factory=list, sa_column=Column(JSON))


class Entity(SQLModel, table=True):
    """A stable node across scans, identified by source + kind + external_id."""

    __table_args__ = (UniqueConstraint("source", "kind", "external_id"),)

    id: int | None = Field(default=None, primary_key=True)
    source: str = Field(index=True)
    kind: str = Field(index=True)
    external_id: str
    name: str
    first_seen_scan: int | None = None
    last_seen_scan: int | None = Field(default=None, index=True)


class EntitySnapshot(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    entity_id: int = Field(foreign_key="entity.id", index=True)
    scan_id: int = Field(foreign_key="scan.id", index=True)
    attributes: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    hash: str


class Relation(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    scan_id: int = Field(foreign_key="scan.id", index=True)
    from_id: int = Field(foreign_key="entity.id")
    to_id: int = Field(foreign_key="entity.id")
    type: str  # runs_on | exposes | routes_to | mounts | member_of


class Change(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    scan_id: int = Field(foreign_key="scan.id", index=True)
    entity_id: int = Field(foreign_key="entity.id", index=True)
    kind: str  # added | removed | modified
    diff: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class Note(SQLModel, table=True):
    """User-written markdown. Survives every scan."""

    entity_id: int = Field(foreign_key="entity.id", primary_key=True)
    markdown: str = ""
    updated_at: datetime = Field(default_factory=now)
