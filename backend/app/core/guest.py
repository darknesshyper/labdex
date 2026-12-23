"""Proxmox guest settings for the rebuild runbook: what `qm create` / `pct create` needs.

The guest config from the Proxmox API uses the same `key: value` format as the command line,
so most keys can be passed back as they are. Disks are the exception: the config names an
existing volume (`local-lvm:vm-100-disk-0,size=32G`), creating one needs `local-lvm:32`.
"""

from __future__ import annotations

import html
import re
import shlex
from typing import Any

from app.core.masking import mask_text

# Keys that matter for a rebuild, in the order they are shown. Anything else is left out:
# runtime state (lock, digest, vmgenid, meta), secrets (cipassword) and noise.
VM_KEYS = (
    "name", "ostype", "machine", "bios", "cpu", "sockets", "cores", "numa", "memory",
    "balloon", "scsihw", "agent", "boot", "onboot", "startup", "protection", "tags",
)  # fmt: skip
LXC_KEYS = (
    "hostname", "ostype", "arch", "unprivileged", "features", "cores", "cpulimit", "memory",
    "swap", "nameserver", "searchdomain", "onboot", "startup", "protection", "tags",
)  # fmt: skip
VM_DISK = re.compile(r"^(scsi|virtio|sata|ide)\d+$|^(efidisk|tpmstate)0$")
LXC_DISK = re.compile(r"^(rootfs|mp\d+)$")
NET = re.compile(r"^net\d+$")
PASSTHROUGH = re.compile(r"^(hostpci|usb|serial|parallel|dev)\d+$")
CLOUD_INIT = re.compile(r"^(ipconfig\d+|ciuser|citype|cicustom)$")
_SIZE = re.compile(r"(?:^|,)size=(\d+(?:\.\d+)?)([KMGT]?)")
RECREATE_NOTE = (
    "Restore it from a backup if you have one. Otherwise this creates the same hardware "
    "with empty disks:"
)
RESTORE_NOTE = (
    "This restores the newest usable backup. `<pbs-storage>` is the name of the backup server "
    "under Datacenter > Storage in Proxmox."
)
_UNITS = {"K": 1 / 1024**2, "M": 1 / 1024, "G": 1, "T": 1024, "": 1 / 1024**3}


def _num(key: str) -> int:
    return int(re.sub(r"\D", "", key) or 0)


def _sorted_keys(config: dict[str, Any], pattern: re.Pattern[str]) -> list[str]:
    """rootfs first, then by name and number: mp2 before mp10."""
    keys = (k for k in config if pattern.match(k))
    return sorted(keys, key=lambda k: (k != "rootfs", re.sub(r"\d", "", k), _num(k)))


def size_gb(value: str) -> float | None:
    m = _SIZE.search(value)
    if not m:
        return None
    gb = float(m.group(1)) * _UNITS[m.group(2)]
    return round(gb, 2)


# Properties whose names look secret but are plain flags (`pre-enrolled-keys=1` on EFI disks).
SAFE_PROPS = {"pre-enrolled-keys"}


def _mask_value(value: str) -> str:
    """Mask a `key=value,key=value` config string per property, so a masked value cannot
    swallow the properties after it."""
    return ",".join(
        part if part.split("=", 1)[0] in SAFE_PROPS else mask_text(part)
        for part in value.split(",")
    )


def is_cloudinit(value: str) -> bool:
    return "cloudinit" in value.split(",", 1)[0]


def is_cdrom(value: str) -> bool:
    if is_cloudinit(value):
        return False  # the cloud-init drive is needed to deliver ipconfig/ciuser
    return "media=cdrom" in value or value.startswith("none,") or value == "none"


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


# The Proxmox community scripts put an HTML banner (logo, ko-fi, GitHub links) into the notes.
_BANNER = re.compile(
    r"<div[^>]*>(?:(?!</div>).)*?(?:community-scripts|helper-scripts)(?:(?!<div).)*?</div>",
    re.IGNORECASE | re.DOTALL,
)
_TAG = re.compile(r"<[^>]+>")


def clean_notes(text: str | None) -> str | None:
    """Proxmox notes as plain text: no script banner, no HTML tags, None if nothing is left."""
    if not text:
        return None
    text = _BANNER.sub("", text)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    lines = [line.rstrip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line.strip() or (out and out[-1]):
            out.append(line.strip() if not line.strip() else line)
    text = "\n".join(out).strip()
    return text or None


def guest_details(kind: str, config: dict[str, Any]) -> dict[str, Any]:
    """The parts of a guest config a rebuild needs, grouped, secrets masked."""
    disk_re = VM_DISK if kind == "vm" else LXC_DISK
    keys = VM_KEYS if kind == "vm" else LXC_KEYS
    clean = {
        k: mask_text(str(v)) if k == "description" else _mask_value(str(v))
        for k, v in config.items()
    }
    disks = []
    for k in _sorted_keys(clean, disk_re):
        v = clean[k]
        if kind == "vm" and is_cdrom(v):
            continue
        volume = v.split(",", 1)[0]
        mount = re.search(r"(?:^|,)mp=([^,]+)", v)
        disks.append(
            {
                "key": k,
                "storage": None if volume.startswith("/") else volume.split(":", 1)[0],
                "volume": volume,
                "size_gb": size_gb(v),
                "mount": mount.group(1) if mount else ("/" if k == "rootfs" else None),
                "bind": volume.startswith("/"),
                "value": v,
            }
        )
    return {
        "settings": {k: clean[k] for k in keys if k in clean},
        "disks": disks,
        "network": {k: clean[k] for k in _sorted_keys(clean, NET)},
        "passthrough": {k: clean[k] for k in _sorted_keys(clean, PASSTHROUGH)},
        "cloud_init": {k: clean[k] for k in _sorted_keys(clean, CLOUD_INIT)},
        "notes": clean_notes(clean.get("description")),
    }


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


def backup_jobs_for(
    vmid: str, jobs: list[dict[str, Any]], node: str | None = None
) -> list[dict[str, Any]]:
    """Scheduled backup jobs (`/cluster/backup`) that include this guest on `node`."""
    found = []
    for job in jobs:
        if node and job.get("node") and job.get("node") != node:
            continue  # the job only backs up guests on another node
        listed = {s.strip() for s in str(job.get("vmid") or "").split(",") if s.strip()}
        excluded = {s.strip() for s in str(job.get("exclude") or "").split(",") if s.strip()}
        if job.get("all") in (1, "1", True):
            included = vmid not in excluded
        elif job.get("pool"):
            included = None  # pool membership is not resolved: show it as "maybe"
        else:
            included = vmid in listed
        if included is False:
            continue
        found.append(
            {
                "id": job.get("id"),
                "schedule": job.get("schedule") or job.get("starttime"),
                "storage": job.get("storage"),
                "mode": job.get("mode"),
                "enabled": job.get("enabled", 1) not in (0, "0", False),
                "pool": job.get("pool"),
                "certain": included is True,
            }
        )
    return found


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
