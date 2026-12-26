"""Every machine once, for tools outside Labdex (issue #78).

Labdex can see one machine several times: a VM in Proxmox, its Linux host over SSH and the
Docker host on it. Ansible and NetBox want one entry, so these are put together here.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from app.core.inventory import HOST_KINDS, Inventory
from app.core.kinds import GUEST_KINDS, Kind, Rel
from app.models import Entity

MACHINE_KINDS = (Kind.NODE, *HOST_KINDS, Kind.DEVICE)


@dataclass
class Machine:
    entity: Entity  # the VM, LXC, node, host or device itself
    attrs: dict[str, Any]
    node: Entity | None = None  # the Proxmox node of a VM or LXC
    # The same machine as a Linux or Docker host.
    layers: list[tuple[Entity, dict[str, Any]]] = field(default_factory=list)

    @property
    def kinds(self) -> set[str]:
        return {self.entity.kind, *(e.kind for e, _ in self.layers)}


def _short(name: str) -> str:
    return name.split(".", 1)[0].strip().lower()


def machine_ids(inv: Inventory) -> dict[int, int]:
    """Entity id -> id of the machine it is or runs on, for hosts, guests, nodes and devices."""
    # The matcher does not link a host scanned on a Proxmox node to the node; the name does.
    nodes = {_short(e.name): e.id for e in inv.by_kind.get(Kind.NODE, [])}

    def machine(entity_id: int) -> int:
        seen: set[int] = set()
        while entity_id not in seen:
            seen.add(entity_id)
            e = inv.entities[entity_id]
            if e.kind in (Kind.NODE, *GUEST_KINDS):
                break
            targets = inv.targets(entity_id, Rel.RUNS_ON)
            below = [t for t in targets if inv.entities[t].kind in MACHINE_KINDS]
            if below:
                entity_id = below[0]
            elif e.kind != Kind.DEVICE:
                entity_id = nodes.get(_short(e.name), entity_id)
        return entity_id

    return {e.id: machine(e.id) for e in inv.entities.values() if e.kind in MACHINE_KINDS}


def machines(inv: Inventory) -> list[Machine]:
    """Sorted by kind (nodes first) and name."""
    found: dict[int, Machine] = {}
    layers: dict[int, list[tuple[Entity, dict[str, Any]]]] = defaultdict(list)
    for entity_id, machine_id in machine_ids(inv).items():
        entity = inv.entities[entity_id]
        if entity_id != machine_id:
            layers[machine_id].append((entity, inv.attrs(entity_id)))
            continue
        node = None
        if entity.kind in GUEST_KINDS:
            targets = [inv.entities[t] for t in inv.targets(entity_id, Rel.RUNS_ON)]
            node = next((t for t in targets if t.kind == Kind.NODE), None)
        found[entity_id] = Machine(entity, inv.attrs(entity_id), node)
    for machine_id, rows in layers.items():
        # Linux before Docker: its address is the one Labdex logs in to.
        found[machine_id].layers = sorted(
            rows, key=lambda row: (row[0].kind != Kind.LINUX_HOST, row[0].name)
        )
    return sorted(
        found.values(),
        key=lambda m: (MACHINE_KINDS.index(Kind(m.entity.kind)), m.entity.name.lower()),
    )


def unique_names(
    entities: Iterable[Entity], clean: Callable[[str], str] = str, limit: int = 200
) -> dict[int, str]:
    """A name per entity id. Names that are equal, in any case, get their id at the source
    (the VMID of a guest) or their kind, so a name does not depend on what else is there or on the order."""
    entities = list(entities)
    first = {e.id: clean(e.name)[:limit] for e in entities}
    count: dict[str, int] = defaultdict(int)
    for name in first.values():
        count[name.lower()] += 1
    names: dict[int, str] = {}
    # Names that are unique from the start are taken first: nothing may push them aside.
    taken = {n.lower() for n in first.values() if count[n.lower()] == 1}
    for e in entities:
        name = first[e.id]
        if count[name.lower()] > 1:
            at_source = clean(e.external_id)[-20:]
            suffix = "-" + (at_source if e.external_id != e.name else e.kind)
            name = base = name[: limit - len(suffix)] + suffix
            number = 2
            while name.lower() in taken:
                name = f"{base[: limit - 4]}-{number}"
                number += 1
            taken.add(name.lower())
        names[e.id] = name
    return names


def slug(text: str, separator: str = "-") -> str:
    return re.sub(r"[^a-z0-9]+", separator, text.lower()).strip(separator)


def incomplete(inv: Inventory) -> bool:
    """Whether the scan could not read every source, so machines can be missing."""
    return bool(inv.scan and inv.scan.status != "ok")
