"""Light-weight security hints from the latest scan. Not a scanner: only things Labdex already
knows from the inside that are worth a second look."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from app.core.inventory import latest_scan
from app.models import Entity, EntitySnapshot, Relation

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
DOCKER_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock")
ALL_INTERFACES = ("0.0.0.0", "::", "[::]", "")
# Ports a reverse proxy itself publishes; flagging them would only add noise.
PROXY_PORTS = {"80", "443"}
OLD_IMAGE = timedelta(days=365)


def _published(port: str) -> tuple[str, str] | None:
    """'0.0.0.0:8080->80/tcp' -> ('0.0.0.0', '8080')."""
    host, arrow, _ = port.partition("->")
    if not arrow:
        return None
    address, _, number = host.rpartition(":")
    return (address, number) if number else None


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _unpinned(reference: str) -> bool:
    if "@sha256:" in reference:
        return False
    name = reference.rsplit("/", 1)[-1]
    return ":" not in name or name.endswith(":latest")


def container_findings(
    attrs: dict[str, Any], routed: bool, now: datetime
) -> list[tuple[str, str, str, dict[str, Any]]]:
    """(severity, kind, English text, params) for one container."""
    found: list[tuple[str, str, str, dict[str, Any]]] = []
    runtime = attrs.get("runtime") or {}
    network = attrs.get("network") or {}
    storage = attrs.get("storage") or {}
    image = attrs.get("image") or {}

    if runtime.get("privileged"):
        found.append(("high", "privileged", "Runs privileged: full access to the host.", {}))
    for bind in storage.get("binds") or []:
        if bind.get("source") in DOCKER_SOCKETS and not bind.get("read_only"):
            found.append(
                (
                    "high",
                    "docker_socket",
                    "Docker socket mounted read-write: the container controls the host's Docker.",
                    {"target": bind.get("target")},
                )
            )
    if "host" in (network.get("networks") or []):
        found.append(
            ("medium", "host_network", "Uses the host network: every port it opens is public.", {})
        )

    open_ports = sorted(
        {
            number
            for p in network.get("ports") or []
            if (parsed := _published(p))
            and parsed[0] in ALL_INTERFACES
            and (number := parsed[1]) not in PROXY_PORTS
        },
        key=lambda n: int(n) if n.isdigit() else 0,
    )
    if open_ports and routed:
        found.append(
            (
                "low",
                "proxy_bypass",
                (
                    f"Port {', '.join(open_ports)} is published on all interfaces although a proxy "
                    "route exists: it can be reached without the proxy."
                ),
                {"ports": ", ".join(open_ports)},
            )
        )
    elif open_ports:
        found.append(
            (
                "medium",
                "open_port",
                (
                    f"Port {', '.join(open_ports)} is published on all interfaces without a proxy "
                    "route."
                ),
                {"ports": ", ".join(open_ports)},
            )
        )

    reference = image.get("reference") or ""
    if reference and _unpinned(reference):
        found.append(
            (
                "low",
                "unpinned_image",
                f"Image {reference} has no version tag: a rebuild can pull something else.",
                {"image": reference},
            )
        )
    created = _parse_time(image.get("created"))
    if created and now - created > OLD_IMAGE:
        found.append(
            (
                "low",
                "old_image",
                f"Image built on {created.date().isoformat()}, more than a year ago.",
                {"date": created.date().isoformat()},
            )
        )
    return found


def security_findings(session: Session, entity_id: int | None = None) -> list[dict[str, Any]]:
    scan = latest_scan(session)
    if scan is None:
        return []
    now = scan.started_at if scan.started_at.tzinfo else scan.started_at.replace(tzinfo=UTC)
    query = (
        select(Entity, EntitySnapshot)
        .join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
        .where(EntitySnapshot.scan_id == scan.id, Entity.kind == "container")
    )
    if entity_id is not None:
        query = query.where(Entity.id == entity_id)
    routed = set(
        session.exec(
            select(Relation.to_id).where(Relation.scan_id == scan.id, Relation.type == "routes_to")
        )
    )
    result = []
    for entity, snapshot in session.exec(query):
        for severity, kind, text, params in container_findings(
            snapshot.attributes, entity.id in routed, now
        ):
            result.append(
                {
                    "severity": severity,
                    "kind": kind,
                    "text": text,
                    "params": params,
                    "entity": {"id": entity.id, "kind": entity.kind, "name": entity.name},
                }
            )
    result.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["entity"]["name"], f["kind"]))
    return result
