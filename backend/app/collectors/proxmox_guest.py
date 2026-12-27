"""Proxmox guest settings that a rebuild needs, read from the guest config with secrets masked."""

from __future__ import annotations

import html
import re
from typing import Any

from app.masking import mask_text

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
