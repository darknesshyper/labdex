"""Backups on a Proxmox Backup Server, matched to the VMs and LXCs they belong to (#60).

PBS names a backup group `vm/101` or `ct/102`, with its namespace in front (`prod/vm/101`). The
VMID is only unique within one Proxmox cluster, so when two known guests share it, the group's
comment decides: Proxmox writes the guest name there by default. Without a clear answer the
group belongs to nobody, and Labdex does not claim that such a guest has no backup.
"""

from __future__ import annotations

import shlex
from collections import defaultdict
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.collectors.base import CollectedEntity
from app.collectors.pbs import BACKUPS_PART
from app.core.kinds import GUEST_KINDS, Kind, Rel
from app.core.upstreams import Index

if TYPE_CHECKING:
    from app.core.inventory import Inventory

GlobalKey = tuple[str, str, str]

# A weekly job is fine; a day of slack keeps it from being flagged just before it runs again.
MAX_AGE = timedelta(days=8)
GUEST_TYPES = {"vm": Kind.VM, "ct": Kind.LXC}  # PBS backup type -> Labdex kind


def group_of(row: dict[str, Any]) -> tuple[str, str, str]:
    """'prod/vm/101' -> ('prod', 'vm', '101'); the root namespace is ''."""
    *namespace, backup_type, backup_id = str(row.get("name") or "//").split("/")
    return "/".join(namespace), backup_type, backup_id


def assign[S: Hashable, G: Hashable](
    stores: Iterable[tuple[S, dict[str, Any]]], guests: Iterable[tuple[G, str, str, str]]
) -> tuple[dict[G, list[tuple[S, dict[str, Any]]]], set[G]]:
    """Which backup groups belong to which guest (key, kind, vmid, name), and the guests for
    which that cannot be told because another guest has the same VMID."""
    by_id: dict[tuple[str, str], list[tuple[G, str]]] = defaultdict(list)
    for key, kind, vmid, name in guests:
        by_id[(kind, vmid)].append((key, name))
    found: dict[G, list[tuple[S, dict[str, Any]]]] = defaultdict(list)
    unclear: set[G] = set()
    for store, attrs in stores:
        for row in attrs.get("backups") or []:
            _, backup_type, backup_id = group_of(row)
            candidates = by_id.get((GUEST_TYPES.get(backup_type, ""), backup_id), [])
            owners = candidates
            if len(candidates) > 1:
                owners = [c for c in candidates if c[1] == row.get("comment")]
            if len(owners) == 1:
                found[owners[0][0]].append((store, row))
            else:
                unclear.update(key for key, _ in candidates)
    return found, unclear


def resolve_backups(
    entities: list[tuple[str, CollectedEntity]],
) -> list[tuple[GlobalKey, GlobalKey, str]]:
    """Links from each datastore to the guests it holds backups of and to its own machine."""
    stores, guests = [], []
    guest_ips, linux_hosts, docker_hosts = Index(), Index(), Index()
    for source, e in entities:
        key = (source, e.kind, e.external_id)
        if e.kind == Kind.BACKUP_STORE:
            stores.append((key, e.attributes))
        elif e.kind in GUEST_KINDS:
            guests.append((key, e.kind, e.external_id, e.name))
            guest_ips.add(e.attributes.get("ips") or [], key)
        elif e.kind == Kind.LINUX_HOST:
            linux_hosts.add([e.attributes.get("address")], key)
        elif e.kind == Kind.DOCKER_HOST:
            docker_hosts.add([e.attributes.get("address")], key)

    links: list[tuple[GlobalKey, GlobalKey, str]] = []
    for store, attrs in stores:
        address = attrs.get("address")
        for index in (guest_ips, linux_hosts, docker_hosts):
            if index.ambiguous(address):
                break  # guessing the next level would name the wrong machine
            if machine := index.get(address):
                links.append((store, machine, Rel.RUNS_ON.value))
                break
    found, _ = assign(stores, guests)
    for guest, rows in found.items():
        links += [(s, guest, Rel.BACKS_UP.value) for s in dict.fromkeys(s for s, _ in rows)]
    return links


def retention_for(attrs: dict[str, Any], namespace: str) -> str | None:
    """What the enabled prune jobs of a datastore keep in this namespace."""
    parts = []
    for job in attrs.get("prune_jobs") or []:
        root = job.get("namespace") or ""
        if not job.get("active") or not job.get("keeps"):
            continue
        if root and namespace != root and not namespace.startswith(f"{root}/"):
            continue
        below = namespace[len(root) :].strip("/")
        depth = len(below.split("/")) if below else 0
        if job.get("max_depth") is not None and depth > job["max_depth"]:
            continue
        parts.append(job["keeps"])
    return "; ".join(dict.fromkeys(parts)) or None


def parse_time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass
class GuestBackups:
    """What the backup servers of a scan know about one guest."""

    rows: list[dict[str, Any]] = field(default_factory=list)  # newest backup first
    # Something could not be read or matched, so a missing backup proves nothing.
    incomplete: bool = False

    @property
    def newest(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None

    def is_recent(self, now: datetime) -> bool:
        """There is a backup to restore from and it is not old."""
        times = [t for r in self.rows if (t := parse_time(r.get("restore_on")))]
        return bool(times) and now - max(times) <= MAX_AGE


def guest_backups(inv: Inventory) -> dict[int, GuestBackups] | None:
    """Per VM and LXC of a scan, its backups; None when the scan has no backup server.
    Use `Inventory.backups`, which works this out once."""
    stores = {e.id: e for e in inv.by_kind[Kind.BACKUP_STORE]}
    if not stores:
        return None
    guests = [e for kind in GUEST_KINDS for e in inv.by_kind[kind]]
    found, unclear = assign(
        [(i, inv.attrs(i)) for i in stores],
        [(g.id, g.kind, g.external_id, g.name) for g in guests],
    )
    unread = any(BACKUPS_PART in (inv.attrs(i).get("unreadable") or []) for i in stores)
    result = {}
    for guest in guests:
        # The scan's links also know guests of a source that failed this time. A group they
        # left alone could belong to one of those.
        linked = set(inv.sources(guest.id, Rel.BACKS_UP))
        rows = []
        for store, row in found.get(guest.id, []):
            if store not in linked:
                unclear.add(guest.id)
                continue
            namespace, _, _ = group_of(row)
            rows.append(
                {
                    **row,
                    "datastore": stores[store].name,
                    "source": stores[store].source,
                    "namespace": namespace,
                    "retention": retention_for(inv.attrs(store), namespace),
                }
            )
        rows.sort(key=lambda r: str(r.get("last_backup_on") or ""), reverse=True)
        result[guest.id] = GuestBackups(rows, unread or guest.id in unclear)
    return result


def restore_plan(
    kind: str, vmid: str, backups: GuestBackups, disks: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The newest backup that did not fail verification, and the command that restores it."""
    usable = [r for r in backups.rows if r.get("restore_on")]
    if not usable:
        return None
    row = max(usable, key=lambda r: r["restore_on"])
    _, backup_type, backup_id = group_of(row)
    # Labdex does not know what Proxmox calls this backup server, so the name stays open.
    volume = f"<pbs-storage>:backup/{backup_type}/{backup_id}/{row['restore_on']}"
    if kind == Kind.VM:
        command = f"qmrestore {volume} {vmid}"
    else:
        command = f"pct restore {vmid} {volume}"
        # Without --storage, pct puts every volume on `local`, which often cannot hold them.
        rootfs = next((d.get("storage") for d in disks if d.get("key") == "rootfs"), None)
        if rootfs:
            command += f" --storage {shlex.quote(rootfs)}"
    return {
        "command": command,
        "datastore": row["datastore"],
        "namespace": row["namespace"],
        "backup_on": row["restore_on"],
        "encrypted": bool(row.get("encrypted")),
    }


Finding = tuple[str, str, str, dict[str, Any]]


def backup_findings(backups: GuestBackups, job_storage: str | None, now: datetime) -> list[Finding]:
    """(severity, kind, English text, params) for one guest. `job_storage` is where an enabled
    Proxmox backup job writes this guest, if there is one."""
    newest = backups.newest
    if newest is None:
        if backups.incomplete:
            return []
        if job_storage:
            text = (
                f"A backup job writes this guest to {job_storage}, but the backup server has "
                "no backup of it."
            )
            return [("low", "backup_not_on_server", text, {"storage": job_storage})]
        text = "No backup of this guest on the backup server."
        return [("medium", "no_backup", text, {})]
    found: list[Finding] = []
    taken = parse_time(newest.get("last_backup_on"))
    if taken is None:
        return found
    date = taken.date().isoformat()
    if newest.get("verify_state") == "failed":
        text = f"The newest backup ({date}) failed verification: it may not be restorable."
        found.append(("high", "backup_verify_failed", text, {"date": date}))
    if now - taken > MAX_AGE and not backups.incomplete:
        text = f"The newest backup is from {date}, more than a week ago."
        found.append(("medium", "old_backup", text, {"date": date}))
    return found
