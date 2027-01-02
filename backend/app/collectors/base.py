"""The collector interface. A collector returns entities and relations, nothing else."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Protocol

from app.collectors.options import SourceOptions
from app.config import SourceConfig

# (kind, external_id) identifies an entity within one source.
Key = tuple[str, str]


@dataclass
class CollectedEntity:
    kind: str
    external_id: str
    name: str
    attributes: dict[str, Any] = field(default_factory=dict)
    # It exists, but only these attributes could be read, for example because its Proxmox node is
    # off. The scan takes the other ones from when it was last seen.
    unread: bool = False

    @property
    def key(self) -> Key:
        return (self.kind, self.external_id)


@dataclass
class CollectedRelation:
    from_key: Key
    to_key: Key
    type: str


@dataclass
class CollectResult:
    entities: list[CollectedEntity] = field(default_factory=list)
    relations: list[CollectedRelation] = field(default_factory=list)


class Collector(Protocol):
    type: ClassVar[str]
    # The pydantic model of its options (app/collectors/options.py).
    Options: ClassVar[type[SourceOptions]]

    def collect(self, source: SourceConfig) -> CollectResult: ...
