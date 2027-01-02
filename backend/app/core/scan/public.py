"""Links a public hostname to what it opens (#232).

A rule of the tunnel leads to whatever answers at its address, found the same way as for a
reverse proxy (app.core.scan.upstreams). If that is the proxy, it also leads to the domain of
that name, and so to the service behind it.
"""

from __future__ import annotations

from collections.abc import Iterable
from fnmatch import fnmatchcase
from typing import Any

from app.collectors.base import CollectedEntity
from app.core.analysis.programs import PROXIES, program
from app.core.scan.upstreams import Backends, dns_answers, is_loopback
from app.kinds import Kind, Rel

GlobalKey = tuple[str, str, str]


def _connector(
    entities: list[tuple[str, CollectedEntity]],
    relations: Iterable[tuple[GlobalKey, GlobalKey, str]],
) -> GlobalKey | None:
    """The machine that `localhost` means for the tunnel: the one cloudflared runs on, if Labdex
    sees exactly one. In a container without the host network, localhost is the container."""
    runs_on = {f: t for f, t, rel in relations if rel == Rel.RUNS_ON}
    machines = set()
    for source, e in entities:
        if program(e.kind, e.attributes) != "cloudflared":
            continue
        networks = (e.attributes.get("network") or {}).get("networks") or []
        if e.kind == Kind.SERVICE or "host" in networks:
            machines.add(runs_on.get((source, e.kind, e.external_id)))
        else:
            machines.add(None)
    return machines.pop() if len(machines) == 1 else None


def resolve_public(
    entities: list[tuple[str, CollectedEntity]],
    backends: Backends,
    relations: list[tuple[GlobalKey, GlobalKey, str]],
) -> list[tuple[GlobalKey, GlobalKey, str]]:
    hosts = [(s, e) for s, e in entities if e.kind == Kind.PUBLIC_HOST]
    if not hosts:
        return []
    answers = dns_answers(entities)
    domains = [((s, e.kind, e.external_id), e) for s, e in entities if e.kind == Kind.DOMAIN]
    routes = {(f, t) for f, t, rel in relations if rel == Rel.ROUTES_TO}
    routed = {t for _, t in routes}
    upstreams = {
        (backends.find(u.get("host"), u.get("port")), u.get("port"))
        for _, e in domains
        for u in (e.attributes.get("proxy") or {}).get("upstreams") or []
    }
    # With several tunnels it is not known which one the cloudflared in the homelab serves.
    tunnels = {(s, e.attributes.get("tunnel")) for s, e in hosts}
    connector = _connector(entities, relations) if len(tunnels) == 1 else None
    names = {(s, e.external_id.rpartition("/")[0], e.name) for s, e in hosts}
    programs = {program(e.kind, e.attributes) for _, e in entities}
    known_proxies = {PROXIES[p] for p in programs if p in PROXIES}

    def find(host: str | None, port: int | None) -> GlobalKey | None:
        if host and is_loopback(host):
            machine = backends.by_key.get(connector)
            if machine is None:
                return None
            address = machine.attributes.get("address") or machine.name
            return backends.find(address, port, loopback=host)
        found = backends.find(host, port)
        if found is None and host and len(answers[host.lower()]) == 1:
            found = backends.find(next(iter(answers[host.lower()])), port)
        return found

    def excluded(source: str, host: CollectedEntity) -> set[str]:
        """Names below a wildcard that it never sees: an earlier rule takes them, or their own
        DNS record leads to another tunnel."""
        tunnel = (source, host.external_id.rpartition("/")[0])
        below = host.name.removeprefix("*")
        elsewhere = {n for s, t, n in names if (s, t) != tunnel and n.endswith(below)}
        return (elsewhere - {host.name}) | set(host.attributes.get("excluded") or [])

    def serves(name: str, domain: str, without: set[str]) -> bool:
        """Whether requests for this public name arrive at the domain of the proxy."""
        if name == domain:
            return True
        return (
            name.startswith("*.")
            and fnmatchcase(domain, name)
            and not any(fnmatchcase(domain, n) for n in without)
        )

    def behind_proxy(target: GlobalKey, port: int | None, domain: GlobalKey) -> bool:
        """False if the tunnel goes straight to another service, past the proxy."""
        if (domain, target) in routes:
            return True
        e = backends.by_key[target]
        if e.kind in (Kind.CONTAINER, Kind.SERVICE):
            if program(e.kind, e.attributes) in PROXIES:
                return True
            # Without the real proxy in sight this may be it, in an image of its own.
            proxy_type = (backends.by_key[domain].attributes.get("proxy") or {}).get("type")
            return target not in routed and proxy_type not in known_proxies
        # A machine can run the proxy next to what the proxy leads to: the port tells them apart.
        return (target, port) not in upstreams

    links: dict[tuple[GlobalKey, GlobalKey, str], None] = {}
    for source, e in hosts:
        key = (source, e.kind, e.external_id)
        targets: list[dict[str, Any]] = e.attributes.get("targets") or []
        without = excluded(source, e)
        for rule in targets:
            target = find(rule.get("host"), rule.get("port"))
            rule["matched"] = backends.by_key[target].name if target else None
            if target:
                links[key, target, Rel.EXPOSES.value] = None
            name = str(rule.get("host_header") or e.name).lower()
            for domain_key, domain in domains:
                if target:
                    reached = serves(name, domain.name, without) and behind_proxy(
                        target, rule.get("port"), domain_key
                    )
                else:
                    # Nothing known at this address: most likely still the domain of that name.
                    reached = bool(rule.get("host")) and name == domain.name
                if reached:
                    links[key, domain_key, Rel.EXPOSES.value] = None
    return list(links)
