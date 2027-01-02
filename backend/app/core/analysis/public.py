"""What is reachable from the internet, as far as the sources say (#232)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlmodel import Session, select

from app.core.analysis.inventory import latest_scan
from app.kinds import Kind, Rel
from app.models import Entity, EntitySnapshot, Relation


def _ref(e: Entity) -> dict[str, Any]:
    return {"id": e.id, "kind": e.kind, "name": e.name}


def public_hosts(session: Session) -> list[dict[str, Any]]:
    """The public hostnames of the latest scan with everything they lead to: what the tunnel
    talks to, the domain of a reverse proxy and the services behind it."""
    scan = latest_scan(session)
    if scan is None:
        return []
    hosts = session.exec(
        select(Entity, EntitySnapshot.attributes)
        .join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
        .where(EntitySnapshot.scan_id == scan.id, Entity.kind == Kind.PUBLIC_HOST.value)
        .order_by(Entity.name, Entity.id)
    ).all()
    if not hosts:
        return []  # most homelabs: spares every entry page the relations
    links: dict[int, list[int]] = defaultdict(list)
    for r in session.exec(
        select(Relation)
        .where(Relation.scan_id == scan.id, Relation.type.in_((Rel.EXPOSES, Rel.ROUTES_TO)))
        .order_by(Relation.id)
    ):
        links[r.from_id].append(r.to_id)
    targets = {i for found in links.values() for i in found}
    entities = {e.id: e for e in session.exec(select(Entity).where(Entity.id.in_(targets)))}

    result = []
    for host, attributes in hosts:
        targets = attributes.get("targets") or []
        reached = list(dict.fromkeys(links[host.id]))
        for target in reached:  # grows while it is walked
            reached += [t for t in links[target] if t not in reached]
        result.append(
            {
                **_ref(host),
                "via": attributes.get("public_via"),
                "tunnel": attributes.get("tunnel"),
                "status": attributes.get("tunnel_status"),
                "login_required": bool(attributes.get("login_required")),
                "rules_unknown": bool(attributes.get("rules_unknown")),
                "addresses": [t["url"] for t in targets],
                "unmatched": [t["url"] for t in targets if not t.get("matched")],
                "reaches": [_ref(entities[i]) for i in reached],
            }
        )
    return result
