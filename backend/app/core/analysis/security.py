"""Light-weight security hints from the latest scan. Not a scanner: only things Labdex already
knows from the inside that are worth a second look."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from app.core.analysis.backups import backup_findings
from app.core.analysis.inventory import Inventory, latest_scan
from app.core.analysis.source_results import failed_sources, last_read
from app.kinds import GUEST_KINDS, Kind, Rel, parse_published
from app.models import AcceptedHint, Entity, EntitySnapshot, Relation, Scan

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
DOCKER_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock")
# Host folders whose writable mount gives a container host-level power, by severity.
SENSITIVE_MOUNTS = {
    "/": "high",
    "/etc": "medium",
    "/root": "medium",
    "/boot": "medium",
    "/var/lib/docker": "medium",
}
ALL_INTERFACES = ("0.0.0.0", "::", "")
# Ports a reverse proxy itself publishes; flagging them would only add noise.
PROXY_PORTS = {80, 443}
OLD_IMAGE = timedelta(days=365)
CERTIFICATE_WARNING = timedelta(days=14)
# Hints whose date moves on by itself: still the same hint.
DATED = ("old_image", "old_backup")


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
        raw_source = bind.get("source") or ""
        source = raw_source.rstrip("/") or ("/" if raw_source else "")
        if source in SENSITIVE_MOUNTS and not bind.get("read_only"):
            found.append(
                (
                    SENSITIVE_MOUNTS[source],
                    "sensitive_mount",
                    (
                        f"Host folder {source} mounted read-write at {bind.get('target')}: "
                        "the container can change it on the host."
                    ),
                    {"source": source, "target": bind.get("target")},
                )
            )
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

    published = [parse_published(p) for p in network.get("ports") or []]
    open_ports = [
        str(n)
        for n in sorted(
            {
                p.host_port
                for p in published
                if p and p.address in ALL_INTERFACES and p.host_port not in PROXY_PORTS
            }
        )
    ]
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


def _may_have_missed(session: Session, scan: Scan, kind: Kind) -> bool:
    """Whether a source that failed in this scan has entries of this kind. One that was never
    read may have some: only its data would tell."""
    failed = failed_sources(session, scan)
    return bool(failed) and (
        session.exec(
            select(Entity.id).where(Entity.kind == kind, Entity.source.in_(failed)).limit(1)
        ).first()
        is not None
        or any(last_read(session, name) is None for name in failed)
    )


def _has_kind(session: Session, scan: Scan, kind: Kind) -> bool:
    query = select(Entity.id).join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
    query = query.where(EntitySnapshot.scan_id == scan.id, Entity.kind == kind)
    return session.exec(query.limit(1)).first() is not None


def _monitored(session: Session, scan: Scan) -> set[int] | None:
    """Domains that are monitored, themselves or the container or service behind them. None
    without Uptime Kuma, or when not all of its monitors are known."""
    if not _has_kind(session, scan, Kind.MONITOR) or _may_have_missed(session, scan, Kind.MONITOR):
        return None
    links = select(Relation).where(
        Relation.scan_id == scan.id, Relation.type.in_((Rel.MONITORS, Rel.ROUTES_TO))
    )
    relations = session.exec(links).all()
    watched = {r.to_id for r in relations if r.type == Rel.MONITORS}
    # A monitor on the machine says nothing about the service.
    services = set(
        session.exec(
            select(Entity.id).where(
                Entity.id.in_(watched), Entity.kind.in_((Kind.CONTAINER, Kind.SERVICE))
            )
        )
    )
    return watched | {
        r.from_id for r in relations if r.type == Rel.ROUTES_TO and r.to_id in services
    }


def _guest_findings(
    session: Session, scan: Scan, now: datetime, entity_id: int | None
) -> list[dict[str, Any]]:
    """Backup hints for VMs and LXCs, when the scan read a Proxmox Backup Server."""
    if entity_id is not None:
        entity = session.get(Entity, entity_id)
        if entity is None or entity.kind not in GUEST_KINDS:
            return []  # spares the page of every other entry reading the whole scan
    if not _has_kind(session, scan, Kind.BACKUP_STORE):
        return []
    inv = Inventory(session, scan)
    # A second backup server that could not be read may hold what seems to be missing.
    unread = _may_have_missed(session, scan, Kind.BACKUP_STORE)
    result = []
    for guest_id, backups in (inv.backups or {}).items():
        if entity_id not in (None, guest_id):
            continue
        backups.incomplete = backups.incomplete or unread
        jobs = inv.attrs(guest_id).get("backup_jobs") or []
        storage = next(
            (
                str(j["storage"])
                for j in jobs
                if j.get("enabled") and j.get("certain") and j.get("storage")
            ),
            None,
        )
        guest = inv.entities[guest_id]
        result += [
            {
                "severity": severity,
                "kind": kind,
                "text": text,
                "params": params,
                "entity": {"id": guest.id, "kind": guest.kind, "name": guest.name},
            }
            for severity, kind, text, params in backup_findings(backups, storage, now)
        ]
    return result


def domain_findings(
    attrs: dict[str, Any], now: datetime
) -> list[tuple[str, str, str, dict[str, Any]]]:
    """The certificate of a proxied domain that has expired or soon will."""
    if (attrs.get("proxy") or {}).get("active") is False:
        return []  # switched off in the proxy: nobody sees its certificate
    expires = _parse_time((attrs.get("tls") or {}).get("expires_on"))
    if expires is None or expires - now > CERTIFICATE_WARNING:
        return []
    date = expires.date().isoformat()
    if expires <= now:
        return [
            (
                "high",
                "certificate_expired",
                f"The certificate expired on {date}: browsers refuse the page.",
                {"date": date},
            )
        ]
    return [
        (
            "medium",
            "certificate_expires",
            f"The certificate expires on {date}: check whether its renewal works.",
            {"date": date},
        )
    ]


def hint_key(kind: str, params: dict[str, Any]) -> str:
    """What an accepted hint is recognized by on its entry (#231). Another port, folder or
    certificate is another hint, so it is shown again."""
    parts = [] if kind in DATED else [f"{k}={v}" for k, v in sorted(params.items())]
    return "|".join([kind, *parts])


def _mark_accepted(session: Session, findings: list[dict[str, Any]], entity_id: int | None) -> None:
    query = select(AcceptedHint)
    if entity_id is not None:
        query = query.where(AcceptedHint.entity_id == entity_id)
    accepted = {(a.entity_id, a.key): a for a in session.exec(query)}
    for f in findings:
        f["key"] = hint_key(f["kind"], f["params"])
        row = accepted.get((f["entity"]["id"], f["key"]))
        f["accepted"] = {"reason": row.reason, "accepted_at": row.accepted_at} if row else None


def security_findings(
    session: Session, entity_id: int | None = None, scan: Scan | None = None
) -> list[dict[str, Any]]:
    """Hints from a scan, the latest one unless given. Accepted ones are marked, not left out."""
    scan = scan or latest_scan(session)
    if scan is None:
        return []
    now = scan.started_at if scan.started_at.tzinfo else scan.started_at.replace(tzinfo=UTC)
    query = (
        select(Entity, EntitySnapshot)
        .join(EntitySnapshot, EntitySnapshot.entity_id == Entity.id)
        .where(EntitySnapshot.scan_id == scan.id, Entity.kind.in_(("container", "domain")))
    )
    if entity_id is not None:
        query = query.where(Entity.id == entity_id)
    routed = set(
        session.exec(
            select(Relation.to_id).where(Relation.scan_id == scan.id, Relation.type == "routes_to")
        )
    )
    monitored = _monitored(session, scan)
    result = []
    for entity, snapshot in session.exec(query):
        if entity.kind == "domain":
            found = domain_findings(snapshot.attributes, now)
            active = (snapshot.attributes.get("proxy") or {}).get("active") is not False
            unwatched = monitored is not None and entity.id not in monitored
            # A wildcard has no address of its own that a monitor could watch.
            if active and unwatched and "*" not in entity.name:
                found.append(("low", "not_monitored", "No monitor in Uptime Kuma.", {}))
        else:
            found = container_findings(snapshot.attributes, entity.id in routed, now)
        for severity, kind, text, params in found:
            result.append(
                {
                    "severity": severity,
                    "kind": kind,
                    "text": text,
                    "params": params,
                    "entity": {"id": entity.id, "kind": entity.kind, "name": entity.name},
                }
            )
    result += _guest_findings(session, scan, now, entity_id)
    _mark_accepted(session, result, entity_id)
    result.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["entity"]["name"], f["kind"]))
    return result
