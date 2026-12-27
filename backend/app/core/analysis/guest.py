"""How to rebuild a Proxmox guest: the `qm create` / `pct create` command, its backup and what it
needs on the node (#89).

The guest config from the Proxmox API uses the same `key: value` format as the command line,
so most keys can be passed back as they are. Disks are the exception: the config names an
existing volume (`local-lvm:vm-100-disk-0,size=32G`), creating one needs `local-lvm:32`.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

from app.collectors.proxmox_guest import is_cloudinit, size_gb

RECREATE_NOTE = (
    "Restore it from a backup if you have one. Otherwise this creates the same hardware "
    "with empty disks:"
)
RESTORE_NOTE = (
    "This restores the newest usable backup. `<pbs-storage>` is the name of the backup server "
    "under Datacenter > Storage in Proxmox."
)


def disk_for_create(value: str) -> str | None:
    """`local-lvm:vm-100-disk-0,size=32G,ssd=1` -> `local-lvm:32,ssd=1`. Bind mounts and
    devices (a path, not `storage:volume`) are kept as they are."""
    volume, _, options = value.partition(",")
    if volume.startswith("/"):
        return value
    storage, sep, _ = volume.partition(":")
    if not sep:
        return None
    if is_cloudinit(value):
        return f"{storage}:cloudinit"
    size = size_gb(value)
    rest = [o for o in options.split(",") if o and not o.startswith("size=")]
    if size is None:
        return None
    amount = f"{size:g}" if size >= 1 else "1"
    return ",".join([f"{storage}:{amount}", *rest])


def create_command(kind: str, vmid: str, details: dict[str, Any]) -> str:
    """A `qm create` / `pct create` line that recreates the guest's hardware with empty
    disks. The data comes from the backup; the command is for when there is none."""
    opts: list[tuple[str, str]] = list(details["settings"].items())
    opts += list(details["network"].items())
    for d in details["disks"]:
        value = disk_for_create(d["value"])
        if value:
            opts.append((d["key"], value))
    opts += list(details["passthrough"].items())
    opts += list(details["cloud_init"].items())
    if kind == "vm":
        head = ["qm", "create", vmid]
    else:
        head = ["pct", "create", vmid, "<storage>:vztmpl/<template>"]
    parts = [*head, *(f"--{k} {shlex.quote(str(v))}" for k, v in opts)]
    return " \\\n  ".join([" ".join(parts[: len(head)]), *parts[len(head) :]])


def guest_needs(guest: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """The storages and bridges of `node` that this guest uses, for its runbook. Something the
    guest names but the node does not list is left out: the guest's own config still shows it.
    A part the scan could not read is named in `unreadable`; an older scan has no parts at all."""
    storages = {d.get("storage") for d in guest.get("disks") or []}
    bridges = {
        m.group(1)
        for value in (guest.get("network") or {}).values()
        if (m := re.search(r"(?:^|,)bridge=([^,]+)", str(value)))
    }
    storage, network = node.get("node_storage") or {}, node.get("node_network") or {}
    rows = storage.get("storages") or []
    interfaces = network.get("interfaces") or []
    needed = [
        {k: s.get(k) for k in ("name", "kind", "location", "content")}
        for s in rows
        if s["name"] in storages
    ]
    unreadable = []
    if storages - {None} and "storages" in storage.get("unreadable", []):
        unreadable.append("storages")
    if "locations" in storage.get("unreadable", []) and any(not s["location"] for s in needed):
        unreadable.append("locations")
    if bridges and "interfaces" in network.get("unreadable", []):
        unreadable.append("bridges")
    return {
        "storages": needed,
        "bridges": [
            {k: i.get(k) for k in ("name", "addresses", "attached_to", "vlan_aware", "comment")}
            for i in interfaces
            if i["name"] in bridges
        ],
        "unreadable": unreadable,
    }


def keep_needs(needs: dict[str, Any], earlier: dict[str, Any]) -> None:
    """Fill what this scan could not read from an earlier runbook, and say so in `kept`."""
    needs["kept"] = [part for part in needs.get("unreadable", []) if earlier.get(part)]
    needs.update({part: earlier[part] for part in needs["kept"]})
    if "locations" in needs.get("unreadable", []):
        known = {s["name"]: s.get("location") for s in earlier.get("storages") or []}
        for s in needs["storages"]:
            if not s["location"] and known.get(s["name"]):
                s["location"] = known[s["name"]]
                if "locations" not in needs["kept"]:
                    needs["kept"].append("locations")


def has_active_backup(jobs: list[dict] | None) -> bool | None:
    """True if an enabled job certainly covers the guest; None if the jobs are unknown."""
    if jobs is None:
        return None
    return any(j.get("enabled") and j.get("certain") for j in jobs)


PBS_NONE = "The backup server has no backup of this guest."
PBS_INCOMPLETE = (
    "Labdex found no backup of this guest, but could not read every backup or tell which guest "
    "it belongs to."
)


def restore_text(guest: dict[str, Any]) -> tuple[str, str] | None:
    """Explanation and command to restore a guest from the backup server, if it has a backup."""
    restore = (guest.get("pbs") or {}).get("restore")
    if not restore:
        return None
    where = f"datastore {restore['datastore']}"
    if restore["namespace"]:
        where += f", namespace {restore['namespace']}"
    note = f"{RESTORE_NOTE} The backup is in {where}."
    if restore["encrypted"]:
        note += " It is encrypted: that storage needs the encryption key."
    return note, restore["command"]


def guest_tables(guest: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    """The guest section as titled tables, for the Markdown export and the handbook."""
    from datetime import UTC, datetime

    def when(ts: Any) -> str | None:
        if isinstance(ts, str):
            return ts[:16].replace("T", " ")
        return datetime.fromtimestamp(int(ts), UTC).strftime("%Y-%m-%d %H:%M") if ts else None

    pbs = guest.get("pbs") or {}  # None without a backup server
    needs = guest.get("needs") or {}  # runbooks kept from an older version have none

    def needed(part: str, title: str) -> tuple[str, list[dict[str, Any]]]:
        if part in needs.get("kept", []):
            title += " (from an earlier scan, not readable in the last one)"
        elif part in needs.get("unreadable", []):
            return title, [{"note": "Labdex could not read this from the node."}]
        elif part == "storages" and "locations" in needs.get("kept", []):
            missing = any(not s.get("location") for s in needs["storages"])
            title += (
                " (some locations from an earlier scan, Labdex could not read the others)"
                if missing
                else " (locations from an earlier scan, not readable in the last one)"
            )
        elif part == "storages" and "locations" in needs.get("unreadable", []):
            title += " (Labdex could not read the locations)"
        return title, needs.get(part) or []

    tables = [
        needed("storages", "Storage it needs on the node"),
        needed("bridges", "Bridges it needs on the node"),
        ("Settings", [{"key": k, "value": v} for k, v in guest.get("settings", {}).items()]),
        (
            "Disks and mounts",
            [
                {
                    "key": d["key"],
                    "storage": d.get("storage") or ("bind mount" if d.get("bind") else None),
                    "size": f"{d['size_gb']:g} GB" if d.get("size_gb") else None,
                    "mount": d.get("mount"),
                    "config": d.get("value"),
                }
                for d in guest.get("disks", [])
            ],
        ),
        ("Network", [{"key": k, "value": v} for k, v in guest.get("network", {}).items()]),
        (
            "Passed-through devices",
            [{"key": k, "value": v} for k, v in guest.get("passthrough", {}).items()],
        ),
        ("Cloud-init", [{"key": k, "value": v} for k, v in guest.get("cloud_init", {}).items()]),
        (
            "Backup jobs",
            [
                {
                    "job": j.get("id"),
                    "schedule": j.get("schedule"),
                    "storage": j.get("storage"),
                    "mode": j.get("mode"),
                    "enabled": j.get("enabled"),
                    "note": None
                    if j.get("certain")
                    else f"if the guest is in pool {j.get('pool')}",
                }
                for j in guest.get("backup_jobs") or []
            ]
            if guest.get("backup_jobs") is not None
            else [{"job": "–", "note": "Labdex could not read the backup jobs from Proxmox."}],
        ),
        (
            "Backups on the backup server"
            + (" (may be incomplete)" if pbs.get("incomplete") and pbs.get("backups") else ""),
            [
                {
                    "datastore": b.get("datastore"),
                    "namespace": b.get("namespace"),
                    "last backup": when(b.get("last_backup_on")),
                    "verified": b.get("verify_state"),
                    "kept": b.get("backup_count"),
                    "retention": b.get("retention"),
                    "encrypted": b.get("encrypted"),
                }
                for b in pbs.get("backups") or []
            ]
            or ([{"note": PBS_INCOMPLETE if pbs["incomplete"] else PBS_NONE}] if pbs else []),
        ),
        (
            "Snapshots",
            [
                {"name": s.get("name"), "taken": when(s.get("time")), "note": s.get("description")}
                for s in guest.get("snapshots", [])
            ],
        ),
    ]
    return [(title, rows) for title, rows in tables if rows]
