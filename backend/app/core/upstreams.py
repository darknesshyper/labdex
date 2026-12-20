"""Links a domain's proxy upstreams (host:port) to whatever answers there.

Order of preference for an upstream `host:port`:
1. a container whose name, Compose service or container IP is `host` (Docker DNS / bridge IP)
2. a Docker host at `host` with a container that publishes `port` there
3. a Linux host at `host` with a systemd service listening on `port`
4. the Docker or Linux host itself
5. a VM or LXC with that IP or name

A name or address that two candidates share is ambiguous and never matches. Each upstream gets
`matched` set to the target's name, or None so the UI can show what Labdex could not place.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

from app.collectors.base import CollectedEntity
from app.core.kinds import parse_published

GlobalKey = tuple[str, str, str]


def norm(value: str) -> str:
    """Canonical form, so '2001:db8:0::1' and '2001:db8::1' or 'Host' and 'host' compare equal."""
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return value.strip().lower()


class Index:
    """candidate -> key, dropping candidates that point to more than one key."""

    def __init__(self) -> None:
        self._map: dict[str, GlobalKey] = {}
        self._ambiguous: set[str] = set()

    def add(self, candidates: Iterable[str | None], key: GlobalKey) -> None:
        for c in candidates:
            if not c:
                continue
            c = norm(str(c))
            if c in self._map and self._map[c] != key:
                self._ambiguous.add(c)
            self._map[c] = key

    def get(self, candidate: str | None) -> GlobalKey | None:
        if not candidate:
            return None
        c = norm(candidate)
        return None if c in self._ambiguous else self._map.get(c)

    def ambiguous(self, candidate: str | None) -> bool:
        return bool(candidate) and norm(candidate) in self._ambiguous


def _is_loopback(address: str) -> bool:
    """True for 127.0.0.0/8, ::1 and 'localhost': nothing outside the host can reach those."""
    address = address.strip().strip("[]").split("%", 1)[0]
    if address.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


ANY = "*"


def _bind(address: str) -> str:
    """Bind address in canonical form; all wildcard spellings become ANY."""
    address = address.strip().strip("[]").split("%", 1)[0]
    return ANY if address in ("", "*", "0.0.0.0", "::") else norm(address)


def _published_ports(container: CollectedEntity) -> set[tuple[str, int]]:
    """'0.0.0.0:8080->80/tcp' -> {('*', 8080)}. Only TCP can carry HTTP; ports bound to
    loopback only are left out."""
    ports = set()
    for p in (container.attributes.get("network") or {}).get("ports") or []:
        parsed = parse_published(p)
        if parsed and parsed.proto == "tcp" and not _is_loopback(parsed.address):
            ports.add((_bind(parsed.address), parsed.host_port))
    return ports


def _service_ports(service: CollectedEntity) -> set[tuple[str, int]]:
    """'0.0.0.0:53' / '[::]:53' / '10.0.10.2:53' -> {(bind, 53)}; loopback-only ports are left out."""
    ports = set()
    for p in (service.attributes.get("runtime") or {}).get("ports") or []:
        address, _, tail = str(p).rpartition(":")
        if tail.isdigit() and not _is_loopback(address):
            ports.add((_bind(address), int(tail)))
    return ports


def _fitting(bound: list[tuple[str, GlobalKey]] | None, addresses: set[str]) -> set[GlobalKey]:
    """Backends whose bind address is a wildcard or one of `addresses`."""
    return {key for bind, key in bound or [] if bind == ANY or bind in addresses}


def _port_backend(*candidates: set[GlobalKey]) -> GlobalKey | None:
    """First non-empty candidate set decides: its single backend, or None if several fit, so
    neither inventory order nor a less specific kind of backend breaks the tie."""
    for keys in candidates:
        if keys:
            return next(iter(keys)) if len(keys) == 1 else None
    return None


def resolve(
    entities: list[tuple[str, CollectedEntity]],
    relations: Iterable[tuple[GlobalKey, GlobalKey, str]] = (),
) -> list[tuple[GlobalKey, GlobalKey, str]]:
    by_key = {(s, e.kind, e.external_id): e for s, e in entities}
    runs_on = {f: t for f, t, rel in relations if rel == "runs_on"}

    containers, docker_hosts, linux_hosts, guests = Index(), Index(), Index(), Index()
    published: dict[tuple[GlobalKey, int], list[tuple[str, GlobalKey]]] = {}
    listening: dict[tuple[GlobalKey, int], list[tuple[str, GlobalKey]]] = {}
    for key, e in by_key.items():
        a = e.attributes
        if e.kind == "container":
            network = a.get("network") or {}
            compose = a.get("compose") or {}
            containers.add([e.name, compose.get("service"), *(network.get("ips") or [])], key)
            host = runs_on.get(key)
            for bind, port in _published_ports(e) if host else ():
                published.setdefault((host, port), []).append((bind, key))
        elif e.kind == "docker_host":
            docker_hosts.add([a.get("address"), e.name], key)
        elif e.kind == "linux_host":
            linux_hosts.add([a.get("address"), e.name], key)
        elif e.kind == "service":
            host = runs_on.get(key)
            for bind, port in _service_ports(e) if host else ():
                listening.setdefault((host, port), []).append((bind, key))
        elif e.kind in ("vm", "lxc"):
            guests.add([*(a.get("ips") or []), e.name], key)

    links = []
    for key, e in by_key.items():
        if e.kind != "domain":
            continue
        for upstream in (e.attributes.get("proxy") or {}).get("upstreams") or []:
            host, port = upstream.get("host"), upstream.get("port")
            docker_host, linux_host = docker_hosts.get(host), linux_hosts.get(host)
            addresses = {norm(host)} if host else set()
            for h in (docker_host, linux_host):
                if h and by_key[h].attributes.get("address"):
                    addresses.add(norm(by_key[h].attributes["address"]))
            target = (
                containers.get(host)
                or _port_backend(
                    _fitting(published.get((docker_host, port)), addresses),
                    _fitting(listening.get((linux_host, port)), addresses),
                )
                or docker_host
                or linux_host
                or guests.get(host)
            )
            upstream["matched"] = by_key[target].name if target else None
            if target:
                links.append((key, target, "routes_to"))
    return links
