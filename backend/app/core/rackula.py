"""Export the physical machines as a starting rack layout for Rackula (issue #15).

Rackula (https://github.com/RackulaLives/Rackula) saves layouts as `<name>.Rackula.zip` with
`<name>/<name>.yaml` inside (schema 1.0, see its docs/reference/SCHEMA.md). Labdex knows which
machines exist, not where they sit or how tall they are, so every physical host becomes a 1U
server stacked from the top of the rack; the user moves and resizes them in Rackula.

A machine counts as physical when it is a Proxmox node, or a Linux or Docker host that does not
run on a VM, an LXC or another host Labdex knows.
"""

from __future__ import annotations

import io
import re
import uuid
import zipfile
from typing import Any

import yaml
from sqlmodel import Session, select

from app.models import Entity, EntitySnapshot, Relation, Scan

LAYOUT = "homelab"
HOST_KINDS = ("node", "linux_host", "docker_host")
COLOURS = {"node": "#6366F1", "linux_host": "#F43F5E", "docker_host": "#2563EB"}
MODELS = {"node": "Proxmox VE node", "linux_host": "Linux host", "docker_host": "Docker host"}
# Stable ids, so a re-export of the same machine gets the same placement id.
NAMESPACE = uuid.UUID("6f0c1f5e-2b8a-4a0e-9d61-6c2f3b7e1a15")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "device"


def _notes(kind: str, attrs: dict[str, Any]) -> str:
    parts = []
    if attrs.get("cpus") or attrs.get("cores"):
        parts.append(f"{attrs.get('cpus') or attrs.get('cores')} CPUs")
    memory = attrs.get("memory_bytes")
    if memory:
        parts.append(f"{memory / 2**30:.0f} GiB RAM")
    for key in ("os", "kernel", "address", "docker_version"):
        if attrs.get(key):
            parts.append(f"{key.replace('_', ' ')}: {attrs[key]}")
    parts.append(f"from Labdex ({kind.replace('_', ' ')})")
    return "; ".join(parts)[:1000]


def physical_hosts(session: Session) -> list[tuple[Entity, dict[str, Any]]]:
    scan = session.exec(
        select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
    ).first()
    if scan is None:
        return []
    rows = session.exec(
        select(Entity, EntitySnapshot)
        .join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
        .where(EntitySnapshot.scan_id == scan.id, Entity.kind.in_(HOST_KINDS))
    ).all()
    # A host that runs on something else is virtual or the same machine seen twice.
    runs_on = set(
        session.exec(
            select(Relation.from_id).where(Relation.scan_id == scan.id, Relation.type == "runs_on")
        )
    )
    return distinct_hosts([(e, s.attributes) for e, s in rows], runs_on)


def _short(name: str) -> str:
    return name.split(".", 1)[0].strip().lower()


def distinct_hosts(
    hosts: list[tuple[Entity, dict[str, Any]]], runs_on: set[int | None]
) -> list[tuple[Entity, dict[str, Any]]]:
    """One entry per physical machine.

    Drops hosts that run on something else, and Linux or Docker hosts scanned on a Proxmox node:
    the matcher does not link those to the node, but they share its host name.
    """
    nodes = {_short(e.name) for e, _ in hosts if e.kind == "node"}
    order = {kind: i for i, kind in enumerate(HOST_KINDS)}
    return sorted(
        (
            (e, attrs)
            for e, attrs in hosts
            if e.id not in runs_on and not (e.kind != "node" and _short(e.name) in nodes)
        ),
        key=lambda row: (order[row[0].kind], row[0].name),
    )


UNITS_PER_U = 6


def build_layout(hosts: list[tuple[Entity, dict[str, Any]]], height: int = 42) -> dict[str, Any]:
    height = max(height, len(hosts), 1)
    device_types, devices = [], []
    for i, (entity, attrs) in enumerate(hosts):
        slug = f"labdex-{_slug(entity.kind)}-{_slug(entity.name)}-{entity.id}"
        device_types.append(
            {
                "slug": slug,
                "manufacturer": "Labdex",
                "model": f"{MODELS[entity.kind]}: {entity.name}"[:100],
                "u_height": 1,
                "is_full_depth": True,
                "colour": COLOURS[entity.kind],
                "category": "server",
                "tags": ["labdex"],
            }
        )
        devices.append(
            {
                "id": str(
                    uuid.uuid5(NAMESPACE, f"{entity.source}/{entity.kind}/{entity.external_id}")
                ),
                "device_type": slug,
                # Rackula stores positions in internal units, 6 per U (UNITS_PER_U):
                # U40 is 240. A plain U number would land at U7.
                "position": (height - i) * UNITS_PER_U,
                "face": "front",
                "name": entity.name[:100],
                "notes": _notes(entity.kind, attrs),
            }
        )
    return {
        "version": "1.0.0",
        "metadata": {
            "id": str(uuid.uuid5(NAMESPACE, LAYOUT)),
            "name": "Homelab (from Labdex)",
            "schema_version": "1.0",
        },
        "name": "Homelab (from Labdex)",
        "racks": [
            {
                "id": "rack-0",
                "name": "Homelab",
                "height": height,
                "width": 19,
                "desc_units": False,
                "form_factor": "4-post-cabinet",
                "starting_unit": 1,
                "position": 0,
                "devices": devices,
            }
        ],
        "device_types": device_types,
        "settings": {"display_mode": "label", "show_labels_on_images": False},
    }


def rackula_zip(layout: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            f"{LAYOUT}/{LAYOUT}.yaml",
            yaml.safe_dump(layout, sort_keys=False, allow_unicode=True),
        )
    return buffer.getvalue()
