"""Loads a fictional homelab from YAML. Used for screenshots, the demo instance and UI work."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import yaml

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.config import SourceConfig

DEFAULT_FILE = Path(__file__).resolve().parents[3] / "demo" / "homelab.yaml"


class DemoCollector:
    type: ClassVar[str] = "demo"

    def collect(self, source: SourceConfig) -> CollectResult:
        path = Path(source.options.get("file", DEFAULT_FILE))
        raw = yaml.safe_load(path.read_text())
        result = CollectResult()
        for e in raw["entities"]:
            result.entities.append(
                CollectedEntity(
                    kind=e["kind"],
                    external_id=e["id"],
                    name=e.get("name", e["id"]),
                    attributes=e.get("attributes", {}),
                )
            )
        kinds = {e.external_id: e.kind for e in result.entities}
        for r in raw.get("relations", []):
            result.relations.append(
                CollectedRelation(
                    from_key=(kinds[r["from"]], r["from"]),
                    to_key=(kinds[r["to"]], r["to"]),
                    type=r["type"],
                )
            )
        return result

    def test_connection(self, source: SourceConfig) -> bool:
        return True
