"""Loads a fictional homelab from YAML. Used for screenshots, the demo instance and UI work."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any, ClassVar

import yaml
from pydantic import ConfigDict

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.collectors.image_registry import RegistryError
from app.collectors.options import SourceOptions, opt, parse
from app.config import SourceConfig

DEFAULT_FILE = Path(__file__).resolve().parents[3] / "demo" / "homelab.yaml"


class DemoOptions(SourceOptions):
    # The demo ignores other options; tests use them to check that options never leak.
    model_config = ConfigDict(extra="allow")

    file: str | None = opt(None, ui=False)


def _relative_times(value: Any) -> Any:
    """`now-19h` -> that time, so the backups of the demo do not grow old with the file."""
    if isinstance(value, dict):
        return {k: _relative_times(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_relative_times(v) for v in value]
    if isinstance(value, str) and (m := re.fullmatch(r"now-(\d+)h", value)):
        then = datetime.now(UTC) - timedelta(hours=int(m.group(1)))
        return then.strftime("%Y-%m-%dT%H:00:00Z")
    return value


class DemoCollector:
    type: ClassVar[str] = "demo"
    Options: ClassVar[type[SourceOptions]] = DemoOptions

    def collect(self, source: SourceConfig) -> CollectResult:
        path = Path(parse(DemoOptions, source).file or DEFAULT_FILE)
        raw = yaml.safe_load(path.read_text())
        result = CollectResult()
        for e in raw["entities"]:
            result.entities.append(
                CollectedEntity(
                    kind=e["kind"],
                    external_id=e["id"],
                    name=e.get("name", e["id"]),
                    attributes=_relative_times(e.get("attributes", {})),
                )
            )
        kinds: dict[str, str] = {}
        for e in result.entities:
            kinds.setdefault(e.external_id, e.kind)
        for r in raw.get("relations", []):
            # from_kind / to_kind disambiguate ids used by two kinds (container and project).
            result.relations.append(
                CollectedRelation(
                    from_key=(r.get("from_kind", kinds[r["from"]]), r["from"]),
                    to_key=(r.get("to_kind", kinds[r["to"]]), r["to"]),
                    type=r["type"],
                )
            )
        return result


@cache
def _registries() -> dict[str, Any]:
    return yaml.safe_load(DEFAULT_FILE.read_text())["registries"]


class DemoRegistry:
    """Stands in for app/collectors/image_registry.py: the demo never goes online."""

    def __init__(self, host: str):
        self._images = _registries().get(host, {})

    def tags(self, repository: str) -> list[str]:
        return self._image(repository)["tags"]

    def digest(self, repository: str, tag: str) -> str | None:
        return self._image(repository)["digest"]

    def _image(self, repository: str) -> dict[str, Any]:
        if repository not in self._images:
            raise RegistryError("no_access")
        return self._images[repository]
