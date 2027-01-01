"""Entity kinds, relation types and Docker's port format, in one place (#134).

Values are plain strings in the database and the API; the enums are `str` subclasses, so
`Kind.VM == "vm"`. A new kind also needs an entry in `frontend/src/lib/kinds.ts`.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import NamedTuple


class Kind(StrEnum):
    NODE = "node"  # Proxmox node
    VM = "vm"
    LXC = "lxc"
    DOCKER_HOST = "docker_host"
    LINUX_HOST = "linux_host"
    CONTAINER = "container"
    SERVICE = "service"  # systemd unit on a Linux host
    COMPOSE_PROJECT = "compose_project"
    DOMAIN = "domain"  # reverse proxy route
    DNS_RECORD = "dns_record"
    DHCP_LEASE = "dhcp_lease"
    BACKUP_STORE = "backup_store"  # datastore of a Proxmox Backup Server
    DNS_SERVER = "dns_server"  # AdGuard Home or Pi-hole itself, one per source
    MONITOR = "monitor"  # one monitor of Uptime Kuma
    PUBLIC_HOST = "public_host"  # a hostname that is reachable from the internet
    DEVICE = "device"  # entered by hand: router, switch, UPS, ... (app/core/analysis/devices.py)


class Rel(StrEnum):
    RUNS_ON = "runs_on"
    ROUTES_TO = "routes_to"
    DEPENDS_ON = "depends_on"
    MEMBER_OF = "member_of"
    RESOLVES_TO = "resolves_to"
    MOUNTS = "mounts"
    BACKS_UP = "backs_up"
    MONITORS = "monitors"
    EXPOSES = "exposes"  # public hostname -> what it opens
    CONNECTED_TO = "connected_to"  # gets its network or power from: node -> switch, node -> UPS


GUEST_KINDS = (Kind.VM, Kind.LXC)


class PublishedPort(NamedTuple):
    address: str  # as Docker wrote it, without [] around IPv6; "0.0.0.0" / "::" for all
    host_port: int
    container_port: int | None
    proto: str


_PUBLISHED = re.compile(r"^(.*):(\d+)->(\d+)?(?:/(\w+))?$")


def parse_published(port: str) -> PublishedPort | None:
    """Docker's "0.0.0.0:8080->80/tcp" -> PublishedPort("0.0.0.0", 8080, 80, "tcp")."""
    m = _PUBLISHED.match(str(port).strip())
    if not m:
        return None
    address, host_port, container_port, proto = m.groups()
    return PublishedPort(
        address.strip("[]"),
        int(host_port),
        int(container_port) if container_port else None,
        proto or "tcp",
    )
