"""Reads a Proxmox Backup Server. An API token with the DatastoreAudit role is enough: it lists
backups but cannot read what is in them."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, ClassVar

from app.collectors.base import CollectedEntity, CollectResult
from app.collectors.options import SourceOptions, opt, parse, secret
from app.config import SourceConfig
from app.core.masking import mask_text

log = logging.getLogger(__name__)

# Listing thousands of snapshots on spinning disks takes longer than proxmoxer's 5 seconds.
TIMEOUT = 60
# `unreadable` of a datastore names this part when its backup list is incomplete.
BACKUPS_PART = "backups"
KEEP = ("last", "hourly", "daily", "weekly", "monthly", "yearly")


def snapshot_time(epoch: int) -> str:
    """The way PBS writes it in a snapshot path: 2026-12-20T01:00:02Z."""
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _gb(value: Any) -> float | None:
    return round(value / 2**30, 1) if isinstance(value, (int, float)) else None


def _state(snapshot: dict[str, Any]) -> str:
    return (snapshot.get("verification") or {}).get("state") or "unverified"


def _encrypted(snapshot: dict[str, Any]) -> bool:
    files = snapshot.get("files") or []
    return any(isinstance(f, dict) and f.get("crypt-mode") == "encrypt" for f in files)


def backup_rows(namespace: str, snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per backup group from `/admin/datastore/{store}/snapshots`."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for s in snapshots:
        # A backup that is still running, or was cut off, has no readable manifest and so no size.
        if s.get("size") is not None:
            groups[(s["backup-type"], str(s["backup-id"]))].append(s)
    rows = []
    for (backup_type, backup_id), items in sorted(groups.items()):
        items.sort(key=lambda s: s["backup-time"], reverse=True)
        newest = items[0]
        usable = next((s for s in items if _state(s) != "failed"), None)
        rows.append(
            {
                "name": "/".join(filter(None, (namespace, backup_type, backup_id))),
                "comment": mask_text(newest.get("comment") or "") or None,
                "last_backup_on": snapshot_time(newest["backup-time"]),
                "verify_state": _state(newest),
                # The newest one that did not fail verification: the one to restore.
                "restore_on": snapshot_time(usable["backup-time"]) if usable else None,
                "backup_count": len(items),
                "backup_bytes": newest["size"],
                "encrypted": _encrypted(usable or newest),
            }
        )
    return rows


def keeps(job: dict[str, Any]) -> str | None:
    """{'keep-daily': 7, 'keep-weekly': 4} -> '7 daily, 4 weekly'"""
    return ", ".join(f"{job[f'keep-{k}']} {k}" for k in KEEP if job.get(f"keep-{k}")) or None


def prune_rows(
    store: str, jobs: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    rows = [
        {
            "name": j.get("id"),
            "namespace": j.get("ns") or "",
            "max_depth": j.get("max-depth"),
            "schedule": j.get("schedule"),
            "keeps": keeps(j),
            "active": not j.get("disable"),
        }
        for j in sorted(jobs, key=lambda j: str(j.get("id")))
        if j.get("store") == store
    ]
    if config.get("prune-schedule") and keeps(config):  # set on the datastore itself: before PBS 3
        rows.append(
            {
                "name": store,
                "namespace": "",
                "max_depth": None,
                "schedule": config["prune-schedule"],
                "keeps": keeps(config),
                "active": True,
            }
        )
    return rows


def verify_rows(store: str, jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"name": j.get("id"), "namespace": j.get("ns") or "", "schedule": j.get("schedule")}
        for j in sorted(jobs, key=lambda j: str(j.get("id")))
        if j.get("store") == store
    ]


class PbsOptions(SourceOptions):
    host: str = opt(placeholder="10.0.10.61")
    user: str = opt(suggest="labdex@pbs")
    token_name: str = opt(suggest="labdex")
    token_value: str = secret()
    verify_ssl: bool = True


def _address(host: str) -> str:
    """The host without a port: '10.0.10.61:8007' -> '10.0.10.61', '[fd00::1]:8007' -> 'fd00::1'."""
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.split(":", 1)[0] if host.count(":") == 1 else host


class PbsCollector:
    type: ClassVar[str] = "proxmox_backup"
    Options: ClassVar[type[SourceOptions]] = PbsOptions

    def _api(self, o: PbsOptions):
        from proxmoxer import ProxmoxAPI

        return ProxmoxAPI(
            o.host,
            service="PBS",
            user=o.user,
            token_name=o.token_name,
            token_value=o.token_value,
            verify_ssl=o.verify_ssl,
            timeout=TIMEOUT,
        )

    def collect(self, source: SourceConfig) -> CollectResult:
        o = parse(PbsOptions, source)
        api = self._api(o)
        stores = api.admin.datastore.get() or []
        if not stores:
            # PBS hides what the token may not see instead of refusing the request.
            raise PermissionError(
                "No datastore visible: check the permission. The user and the token each need "
                "the DatastoreAudit role on /datastore."
            )
        errors: list[Exception] = []

        def read(call: Any, unreadable: list[str], part: str, **params: Any) -> Any:
            try:
                return call.get(**params)
            except Exception as exc:  # noqa: BLE001 - e.g. a datastore in maintenance mode
                log.warning("%s unavailable: %s", part, exc)
                if part not in unreadable:
                    unreadable.append(part)
                if part == BACKUPS_PART:
                    errors.append(exc)
                return None

        shared: list[str] = []
        prune_jobs = read(api.config.prune, shared, "prune_jobs")
        verify_jobs = read(api.config.verify, shared, "verify_jobs")
        configs = {c.get("name"): c for c in read(api.config.datastore, shared, "config") or []}

        result = CollectResult()
        any_read = False
        for store in sorted(stores, key=lambda s: s["store"]):
            name = store["store"]
            store_api = api.admin.datastore(name)
            config = configs.get(name, {})
            unreadable = list(shared)
            usage = read(store_api.status, unreadable, "usage") or {}
            namespaces = read(store_api.namespace, unreadable, BACKUPS_PART)
            backups: list[dict[str, Any]] = []
            for ns in sorted(n.get("ns") or "" for n in namespaces or []):
                # Only named namespaces are passed on: the root one is the default.
                params = {"ns": ns} if ns else {}
                snapshots = read(store_api.snapshots, unreadable, BACKUPS_PART, **params)
                if snapshots is not None:
                    any_read = True
                    backups += backup_rows(ns, snapshots)
            attributes: dict[str, Any] = {
                "address": _address(o.host),
                "description": mask_text(store.get("comment") or "") or None,
                "path": config.get("path"),
                "used_gb": _gb(usage.get("used")),
                "total_gb": _gb(usage.get("total")),
                "gc_schedule": config.get("gc-schedule"),
                "prune_jobs": None if prune_jobs is None else prune_rows(name, prune_jobs, config),
                "verify_jobs": None if verify_jobs is None else verify_rows(name, verify_jobs),
                "backups": backups,
            }
            if unreadable:
                attributes["unreadable"] = unreadable
            result.entities.append(
                CollectedEntity(
                    kind="backup_store", external_id=name, name=name, attributes=attributes
                )
            )
        if errors and not any_read:
            raise errors[0]  # nothing was read: a failed source keeps its last data
        return result
