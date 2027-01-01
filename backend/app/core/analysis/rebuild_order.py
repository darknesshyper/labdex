"""In which order to rebuild several machines (#230).

What a host needs comes before it: its Proxmox node and whatever it or anything on it depends on.
Apart from that the nodes come first, then DNS servers, then reverse proxies, then the rest.

Each runbook holds the part of its own host (`host_places`), so the order can still be given when
Proxmox is down and only the kept runbooks are left: that is when somebody needs it.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from app.core.analysis.databases import image_name
from app.core.analysis.machines import machine_ids
from app.kinds import Kind, Rel
from app.models import Entity

if TYPE_CHECKING:
    from app.core.analysis.inventory import Inventory

NEEDS = (Rel.RUNS_ON, Rel.DEPENDS_ON, Rel.CONNECTED_TO)
ROLES = ("node", "dns", "proxy")  # in the order they are rebuilt

DNS_SERVERS = {"adguardhome", "pihole", "pihole-ftl"}
# Image or unit name -> proxy type of the domains it serves.
PROXIES = {
    "traefik": "traefik",
    "caddy": "caddy",
    "nginx-proxy-manager": "nginx_proxy_manager",
}


def _program(inv: Inventory, entity: Entity) -> str:
    """The name of what a container or systemd service runs, as its image or unit says."""
    attributes = inv.attrs(entity.id)
    if entity.kind == Kind.CONTAINER:
        return image_name((attributes.get("image") or {}).get("reference") or "")
    unit = (attributes.get("unit") or {}).get("name") or ""
    return unit.removesuffix(".service").lower()


def _owners(inv: Inventory, hosts: list[Entity]) -> dict[int, int]:
    """Entity id -> the host or node it belongs to. A node that Labdex also reads over SSH is
    one machine: the host, which has the runbook."""
    owner = {e.id: host.id for host in hosts for e in inv.subtree(host.id)}
    for project in inv.by_kind[Kind.COMPOSE_PROJECT]:
        for member in inv.sources(project.id, Rel.MEMBER_OF):
            if member in owner:
                owner[project.id] = owner[member]
    owner.update({n.id: n.id for n in inv.by_kind[Kind.NODE]})
    machine = machine_ids(inv)
    for host in hosts:
        if inv.entities[machine[host.id]].kind == Kind.NODE:
            owner[machine[host.id]] = host.id
    return owner


def _needed(inv: Inventory, owner: dict[int, int], nodes: set[int], start: list[int]) -> set[int]:
    """The hosts and nodes that these entities of one host need, also through a device or node."""
    seen, queue, found = set(start), list(start), set()
    for current in queue:  # grows while it is walked
        for rel in NEEDS:
            for target in inv.targets(current, rel):
                if target in seen:
                    continue
                seen.add(target)
                if target in owner:
                    found.add(owner[target])
                if target not in owner or target in nodes:
                    queue.append(target)
    return found


def host_places(inv: Inventory) -> dict[int, dict[str, Any]]:
    """Per host: its roles, what it `needs` to run, and the DNS servers and reverse proxies it
    `uses`, which are worth having first but never turn the order around."""
    hosts = inv.hosts()
    owner = _owners(inv, hosts)
    nodes = {n.id for n in inv.by_kind[Kind.NODE]}
    members: dict[int, list[int]] = defaultdict(list)
    for entity_id, host_id in owner.items():
        members[host_id].append(entity_id)

    roles: dict[int, set[str]] = defaultdict(set)
    for node_id in nodes:
        roles[owner[node_id]].add("node")
    dns_of: dict[str, int] = {}  # source of the records -> the host of that DNS server
    for server in inv.by_kind[Kind.DNS_SERVER]:
        if server.id in owner:
            dns_of[server.source] = owner[server.id]
            roles[owner[server.id]].add("dns")
    serving = {(inv.attrs(d.id).get("proxy") or {}).get("type") for d in inv.by_kind[Kind.DOMAIN]}
    proxies: dict[str, set[int]] = defaultdict(set)  # proxy type -> the hosts it runs on
    for e in [*inv.by_kind[Kind.CONTAINER], *inv.by_kind[Kind.SERVICE]]:
        if e.id not in owner:
            continue
        program = _program(inv, e)
        if program in DNS_SERVERS:
            roles[owner[e.id]].add("dns")
        # Caddy can also be just a web server: with known domains, only what serves them counts.
        elif program in PROXIES and (not serving or PROXIES[program] in serving):
            roles[owner[e.id]].add("proxy")
            proxies[PROXIES[program]].add(owner[e.id])

    uses: dict[int, set[int]] = defaultdict(set)
    for record in inv.by_kind[Kind.DNS_RECORD]:
        for target in inv.targets(record.id, Rel.RESOLVES_TO):
            if target in owner and record.source in dns_of:
                uses[owner[target]].add(dns_of[record.source])
    for domain in inv.by_kind[Kind.DOMAIN]:
        behind = proxies.get((inv.attrs(domain.id).get("proxy") or {}).get("type"), set())
        for target in inv.targets(domain.id, Rel.ROUTES_TO):
            # With two proxies of a type it is not known which one serves the domain.
            if target in owner and len(behind) == 1:
                uses[owner[target]] |= behind

    def refs(ids: set[int], host_id: int) -> list[dict[str, Any]]:
        found = sorted((inv.entities[i] for i in ids - {host_id}), key=lambda e: e.id)
        return [{"id": e.id, "name": e.name, "kind": e.kind} for e in found]

    return {
        host.id: {
            "roles": [r for r in ROLES if r in roles[host.id]],
            "needs": refs(_needed(inv, owner, nodes, members[host.id]), host.id),
            "uses": refs(uses[host.id], host.id),
        }
        for host in hosts
    }


def rebuild_order(books: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The hosts of these runbooks and their Proxmox nodes, in the order to rebuild them. `needs`
    names what comes earlier in the list and has to be there."""
    items: dict[int, dict[str, Any]] = {}
    needs: dict[int, set[int]] = defaultdict(set)
    uses: dict[int, set[int]] = defaultdict(set)
    for book in books:
        host = book["host"]
        place = book.get("place") or {}  # a runbook kept by an older version has none
        items[host["id"]] = {**host, "roles": place.get("roles") or [], "runbook": True}
        needs[host["id"]] = {n["id"] for n in place.get("needs") or []}
        uses[host["id"]] = {n["id"] for n in place.get("uses") or []}
    for book in books:
        for ref in (book.get("place") or {}).get("needs") or []:
            if ref["kind"] == Kind.NODE:
                items.setdefault(ref["id"], {**ref, "roles": ["node"], "runbook": False})

    def rank(item_id: int) -> tuple[int, str, int]:
        item = items[item_id]
        first = min((ROLES.index(r) for r in item["roles"]), default=len(ROLES))
        return first, item["name"].lower(), item_id

    def reachable(start: int) -> set[int]:
        seen, queue = {start}, [start]
        for current in queue:
            new = [n for n in needs[current] if n in items and n not in seen]
            seen.update(new)
            queue += new
        return seen

    reach = {i: reachable(i) for i in list(items)}
    ordered: dict[int, None] = {}

    def place_item(item_id: int) -> None:
        if item_id in ordered:
            return
        for need in sorted((n for n in needs[item_id] if n in items), key=rank):
            # Two that need each other: the one that comes first anyway does not wait.
            if item_id not in reach[need] or rank(need) < rank(item_id):
                place_item(need)
        ordered[item_id] = None

    for item_id in sorted(items, key=rank):
        place_item(item_id)

    position = {item_id: n for n, item_id in enumerate(ordered)}
    return [
        {
            **items[i],
            "needs": [
                {k: items[n][k] for k in ("id", "name", "kind")}
                for n in sorted((needs[i] | uses[i]) & position.keys(), key=position.__getitem__)
                if position[n] < position[i]
            ],
        }
        for i in ordered
    ]
