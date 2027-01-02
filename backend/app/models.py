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
    kind: str = Field(index=True)  # a Kind from app/kinds.py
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
    type: str  # a Rel from app/kinds.py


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


class EntityTag(SQLModel, table=True):
    """A tag set by hand (issue #100). Survives every scan. Tags from the `labdex.tags`
    label are not stored here, they are part of the snapshots."""

    entity_id: int = Field(foreign_key="entity.id", primary_key=True)
    tag: str = Field(primary_key=True)


class AcceptedHint(SQLModel, table=True):
    """A security hint somebody marked as on purpose (issue #231). Survives every scan."""

    entity_id: int = Field(foreign_key="entity.id", primary_key=True)
    key: str = Field(primary_key=True)  # see `hint_key` in app/core/analysis/security.py
    reason: str = ""
    accepted_at: datetime = Field(default_factory=now)


class Device(SQLModel, table=True):
    """A device without an API, entered by hand (issue #98): router, switch, UPS, ...

    Its entity has kind "device" and no snapshots. A scan never touches it; it is added to
    whatever the latest scan saw (app/core/analysis/inventory.py)."""

    entity_id: int = Field(foreign_key="entity.id", primary_key=True)
    device_type: str  # a DeviceType from app/core/analysis/devices.py
    ips: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    links: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    updated_at: datetime = Field(default_factory=now)


class ManualRelation(SQLModel, table=True):
    """A relation entered by hand; at least one end is a device. Belongs to no scan."""

    # An id is never used twice, so an old tab cannot remove a newer connection.
    __table_args__ = (
        UniqueConstraint("from_id", "to_id", "type"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    from_id: int = Field(foreign_key="entity.id", index=True)
    to_id: int = Field(foreign_key="entity.id", index=True)
    type: str  # a Rel from app/kinds.py


class RunbookTask(SQLModel, table=True):
    """State of one open task in a host's rebuild runbook. Survives every scan.

    Generated tasks (key like `secret:immich-server:DB_PASSWORD`) only store whether they are
    done; their text is derived from the scan. Tasks the user adds have a `custom:` key and
    their own text."""

    __table_args__ = (UniqueConstraint("host_id", "key"),)

    id: int | None = Field(default=None, primary_key=True)
    host_id: int = Field(foreign_key="entity.id", index=True)
    key: str
    text: str | None = None
    done: bool = False
    updated_at: datetime = Field(default_factory=now)


class Setting(SQLModel, table=True):
    """Settings changed in the UI. They win over environment variables."""

    key: str = Field(primary_key=True)
    value: str


class ApiToken(SQLModel, table=True):
    """A read-only API token (issue #63). The token itself is never stored, only its hash."""

    id: int | None = Field(default=None, primary_key=True)
    name: str
    token_hash: str = Field(unique=True, index=True)
    created_at: datetime = Field(default_factory=now)
    last_used_at: datetime | None = None


class RunbookSnapshot(SQLModel, table=True):
    """The last runbook of a host built from a scan in which all of its sources were read.

    The export falls back to it when a later scan misses one of those sources, so a partial
    scan never replaces a complete runbook with a gappy one."""

    host_id: int = Field(foreign_key="entity.id", primary_key=True)
    scan_id: int
    scan_started_at: datetime
    sources: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # Entity ids of everything that ran on the host, to recognise it when its guest is missing.
    members: list[int] = Field(default_factory=list, sa_column=Column(JSON))
    book: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class ScanSource(SQLModel, table=True):
    """What one scan got from one source (#131): read or failed, with how much and how long."""

    __table_args__ = (UniqueConstraint("scan_id", "source"),)

    id: int | None = Field(default=None, primary_key=True)
    scan_id: int = Field(foreign_key="scan.id", index=True)
    source: str = Field(index=True)
    status: str  # ok | failed
    error: str | None = None
    entities: int | None = None  # None for rows carried over from before this table existed
    seconds: float | None = None


class ImageCheck(SQLModel, table=True):
    """What the registry last said about an image that a container uses (issue #75).

    Not part of the snapshots: a release of the image is no change in the homelab."""

    # In full and with the digest that runs: docker.io/library/traefik:v3.2@sha256:... After
    # an update the container has another one, so an old answer never applies to it.
    image: str = Field(primary_key=True)
    tried_at: datetime = Field(default_factory=now)
    error: str | None = None  # why the last try failed; what follows is from an earlier one
    checked_at: datetime | None = None
    newer: str | None = None  # tag with the same major version
    newer_major: str | None = None
    digest: str | None = None  # what the image's own tag points to now
