"""Links DNS records and DHCP leases to the machine that owns the address.

An address points to, in this order: a VM or LXC with that IP, a Linux host, a Docker host. A
CNAME points to the record of its target name. Addresses two machines of the same level share
never match, and they do not fall through to the next level either.

A DNS server runs on the machine with the address of its URL. A name in the URL is looked up in
the DNS records, unless a reverse proxy serves it: then it leads to the proxy, not the server.
"""

from __future__ import annotations

from app.collectors.base import CollectedEntity
from app.core.scan.upstreams import Index

GlobalKey = tuple[str, str, str]


def resolve_names(
    entities: list[tuple[str, CollectedEntity]],
) -> list[tuple[GlobalKey, GlobalKey, str]]:
    guests, linux_hosts, docker_hosts, records = Index(), Index(), Index(), Index()
    answers_of: dict[str, list[str]] = {}
    proxied = {e.name.lower().rstrip(".") for _, e in entities if e.kind == "domain"}
    for source, e in entities:
        key = (source, e.kind, e.external_id)
        a = e.attributes
        if e.kind in ("vm", "lxc"):
            guests.add(a.get("ips") or [], key)
        elif e.kind == "linux_host":
            linux_hosts.add([a.get("address")], key)
        elif e.kind == "docker_host":
            docker_hosts.add([a.get("address")], key)
        elif e.kind == "dns_record":
            records.add([e.name], key)
            answers = (e.attributes.get("dns") or {}).get("answers") or []
            answers_of.setdefault(e.name.lower().rstrip("."), []).extend(answers)

    def host_name(name: str | None) -> str | None:
        """A name to look up, unless it is one of the reverse proxy: that leads to the proxy."""
        name = (name or "").lower().rstrip(".")
        return name if name and name not in proxied else None

    def machine(address: str | None) -> GlobalKey | None:
        # Stop at the first level that knows the address: if two guests share it, guessing the
        # host instead would link the name to the wrong machine.
        for index in (guests, linux_hosts, docker_hosts):
            if index.ambiguous(address):
                return None
            if found := index.get(address):
                return found
        return None

    def machines_behind(name: str, seen: frozenset[str] = frozenset()) -> set[GlobalKey]:
        """The machines a DNS name leads to, also through aliases (CNAME)."""
        found = set()
        for answer in filter(None, map(host_name, answers_of.get(name, []))):
            if target := machine(answer):
                found.add(target)
            elif answer not in seen:
                found |= machines_behind(answer, seen | {name})
        return found

    links: list[tuple[GlobalKey, GlobalKey, str]] = []
    for source, e in entities:
        key = (source, e.kind, e.external_id)
        if e.kind == "dns_record":
            targets = []
            for answer in (e.attributes.get("dns") or {}).get("answers") or []:
                target = machine(answer) or records.get(answer)
                if target and target != key and target not in targets:
                    targets.append(target)
            links += [(key, t, "resolves_to") for t in targets]
        elif e.kind == "dhcp_lease":
            target = machine((e.attributes.get("dhcp") or {}).get("ip"))
            if target:
                links.append((key, target, "resolves_to"))
        elif e.kind == "dns_server":
            address = host_name(e.attributes.get("address"))
            target = machine(address)
            if target is None and address:
                found = machines_behind(address)
                target = found.pop() if len(found) == 1 else None
            if target:
                links.append((key, target, "runs_on"))
    return links
