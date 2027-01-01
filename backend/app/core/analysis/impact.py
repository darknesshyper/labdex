"""What breaks if an entity goes down (issue #87).

Walks the relations of one scan backwards from the entity: whatever runs on it, needs it,
routes or resolves to it, mounts it, or (for Compose projects) has it as a member.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable
from typing import Any

# Relation types where the *source* stops working when the *target* goes down.
AFFECTS_SOURCE = {
    "runs_on",
    "depends_on",
    "routes_to",
    "resolves_to",
    "mounts",
    "connected_to",
    "exposes",
}
# Relation types where the *target* is affected when the *source* goes down.
AFFECTS_TARGET = {"member_of"}

# router <- switch <- node <- VM <- Linux host <- Docker host <- container <- domain <- DNS record
MAX_DEPTH = 10

# Entity id -> what is affected directly when it goes down, as (id, relation type).
Edges = dict[int, list[tuple[int, str]]]


def impact_edges(relations: Iterable[tuple[int, int, str]]) -> Edges:
    """The relations of a scan, indexed once to ask `dependents_in` about many entities."""
    edges: Edges = defaultdict(list)
    for src, dst, rel in relations:
        if rel in AFFECTS_SOURCE:
            edges[dst].append((src, rel))
        elif rel in AFFECTS_TARGET:
            edges[src].append((dst, rel))
    for affected in edges.values():
        affected.sort(key=lambda e: (e[1], e[0]))
    return edges


def need_edges(relations: Iterable[tuple[int, int, str]]) -> Edges:
    """The same the other way round: entity id -> what it needs directly."""
    edges: Edges = defaultdict(list)
    for source, affected in impact_edges(relations).items():
        for target, rel in affected:
            edges[target].append((source, rel))
    return edges


def dependents(relations: Iterable[tuple[int, int, str]], entity_id: int) -> list[dict[str, Any]]:
    """`dependents_in` for a single entity."""
    return dependents_in(impact_edges(relations), entity_id)


def dependents_in(edges: Edges, entity_id: int) -> list[dict[str, Any]]:
    """Everything that is affected if `entity_id` is down, as a tree in depth-first order.

    Each item: {"id", "depth", "via": relation type, "through": id of the entity it hangs on}.
    """
    seen = {entity_id}
    out: list[dict[str, Any]] = []
    queue: deque[tuple[int, int]] = deque([(entity_id, 0)])
    while queue:
        current, depth = queue.popleft()
        if depth >= MAX_DEPTH:
            continue
        for nxt, rel in edges.get(current, []):
            if nxt in seen:
                continue
            seen.add(nxt)
            out.append({"id": nxt, "depth": depth + 1, "via": rel, "through": current})
            queue.append((nxt, depth + 1))
    # Shortest paths from the breadth-first walk, listed as a tree: each item under its parent.
    children: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in out:
        children[item["through"]].append(item)
    ordered: list[dict[str, Any]] = []

    def walk(node: int) -> None:
        for child in children.get(node, []):
            ordered.append(child)
            walk(child["id"])

    walk(entity_id)
    return ordered
