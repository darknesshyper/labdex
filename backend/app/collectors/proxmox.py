"""Reads a Proxmox VE cluster. An API token with the PVEAuditor role is enough."""

from __future__ import annotations

import ipaddress
import logging
import re
from typing import Any, ClassVar

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.collectors.options import SourceOptions, opt, parse, secret
from app.collectors.proxmox_guest import backup_jobs_for, guest_details
from app.collectors.proxmox_node import disk_rows, interface_rows, storage_rows, zfs_rows
from app.config import SourceConfig
from app.masking import mask_text

log = logging.getLogger(__name__)

# Interfaces whose addresses say nothing about which guest this is: every Docker host has
# 172.17.0.1 on docker0, so matching on them would link the wrong hosts.
SKIP_INTERFACES = re.compile(
    r"^(lo|docker\d*|br-[0-9a-f]+|veth.*|virbr\d*|cni\d*|flannel.*|cali.*)$"
)


def clean_ip(value: str) -> str | None:
    """'192.168.1.5/24' -> '192.168.1.5'. Loopback, link-local and invalid values -> None."""
    try:
        ip = ipaddress.ip_address(value.split("/")[0].strip())
    except ValueError:
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        return None
    return str(ip)


def _unique(ips: list[str | None]) -> list[str]:
    return list(dict.fromkeys(ip for ip in ips if ip))


def ips_from_agent(data: Any) -> list[str]:
    """Response of qemu/{vmid}/agent/network-get-interfaces."""
    interfaces = data.get("result", []) if isinstance(data, dict) else data or []
    ips = []
    for iface in interfaces:
        if SKIP_INTERFACES.match(iface.get("name", "")):
            continue
        for addr in iface.get("ip-addresses") or []:
            ips.append(clean_ip(addr.get("ip-address", "")))
    return _unique(ips)


def ips_from_lxc_interfaces(data: Any) -> list[str]:
    """Response of lxc/{vmid}/interfaces: [{name, inet, inet6, ...}]."""
    ips = []
    for iface in data or []:
        if SKIP_INTERFACES.match(iface.get("name", "")):
            continue
        for key in ("inet", "inet6"):
            for value in str(iface.get(key) or "").split():
                ips.append(clean_ip(value))
    return _unique(ips)


def ips_from_config(config: dict) -> list[str]:
    """Static addresses: LXC netN 'ip=…,ip6=…', VM cloud-init ipconfigN 'ip=…,ip6=…'."""
    ips = []
    for key, value in config.items():
        if not re.match(r"^(net|ipconfig)\d+$", key):
            continue
        for part in str(value).split(","):
            name, _, val = part.partition("=")
            if name in ("ip", "ip6"):
                ips.append(clean_ip(val))
    return _unique(ips)


def agent_enabled(config: dict) -> bool:
    value = str(config.get("agent", "0"))
    return value.startswith("1") or "enabled=1" in value


class ProxmoxOptions(SourceOptions):
    host: str = opt(placeholder="10.0.10.5")
    user: str = opt(suggest="labdex@pve")
    token_name: str = opt(suggest="labdex")
    token_value: str = secret()
    verify_ssl: bool = True


class ProxmoxCollector:
    type: ClassVar[str] = "proxmox"
    Options: ClassVar[type[SourceOptions]] = ProxmoxOptions

    def _api(self, source: SourceConfig):
        from proxmoxer import ProxmoxAPI

        o = parse(ProxmoxOptions, source)
        return ProxmoxAPI(
            o.host,
            user=o.user,
            token_name=o.token_name,
            token_value=o.token_value,
            verify_ssl=o.verify_ssl,
        )

    def _guest_ips(self, guest_api, kind: str, status: str, config: dict) -> dict:
        """Live addresses from the running guest, else the static ones from its config."""
        error = None
        if status == "running":
            try:
                if kind == "vm" and agent_enabled(config):
                    ips = ips_from_agent(guest_api.agent("network-get-interfaces").get())
                    if ips:
                        return {"ips": ips, "ips_source": "guest_agent"}
                elif kind == "lxc":
                    ips = ips_from_lxc_interfaces(guest_api.interfaces.get())
                    if ips:
                        return {"ips": ips, "ips_source": "lxc_interfaces"}
            except Exception as exc:  # noqa: BLE001 - agent down, no permission, old PVE
                log.warning("Live IPs for %s guest unavailable: %s", kind, exc)
                error = str(exc)[:200]
        static = ips_from_config(config)
        result: dict = {"ips": static, "ips_source": "config" if static else None}
        if error:
            result["ips_error"] = error
        return result

    @staticmethod
    def _snapshots(guest_api) -> list[dict]:
        try:
            snaps = guest_api.snapshot.get()
        except Exception as exc:  # noqa: BLE001 - no permission or old PVE: not essential
            log.warning("Snapshots unavailable: %s", exc)
            return []
        return [
            {
                "name": s.get("name"),
                "time": s.get("snaptime"),
                "description": mask_text(s.get("description") or "") or None,
            }
            for s in snaps or []
            if s.get("name") != "current"
        ]

    @staticmethod
    def _node_details(node_api, definitions: list[dict] | None) -> dict:
        """Storage and network of a node. A part that cannot be read is None and named in
        `unreadable`, so it does not look like "none"."""
        unreadable: list[str] = []

        def read(name: str, rows, call, **params):
            try:
                return rows(call.get(**params) or [])
            except Exception as exc:  # noqa: BLE001 - no permission or old PVE: not essential
                log.warning("%s unavailable: %s", name, exc)
                unreadable.append(name)
                return None

        storage = {
            "storages": read(
                "storages", lambda r: storage_rows(r, definitions or []), node_api.storage
            ),
            "zfs_pools": read("zfs_pools", zfs_rows, node_api.disks.zfs),
            # Without SMART: reading it can wake up sleeping disks on every scan.
            "disks": read("disks", disk_rows, node_api.disks.list, skipsmart=1),
        }
        if definitions is None and storage["storages"]:
            unreadable.append("locations")
        if unreadable:
            storage["unreadable"] = unreadable
            unreadable = []
        network: dict = {"interfaces": read("interfaces", interface_rows, node_api.network)}
        if unreadable:
            network["unreadable"] = unreadable
        return {"node_storage": storage, "node_network": network}

    @staticmethod
    def _offline_node(node: dict, guests: list[dict]) -> CollectResult:
        """A node that is off cannot answer, but the rest of the cluster still knows its guests.
        Only what it says about them is read; the scan keeps what it knew before."""
        known = {"cpus": node.get("maxcpu"), "memory_bytes": node.get("maxmem")}
        n = CollectedEntity(
            kind="node",
            external_id=node["node"],
            name=node["node"],
            attributes={"status": "offline", **{k: v for k, v in known.items() if v}},
            unread=True,
        )
        result = CollectResult(entities=[n])
        for guest in guests:
            kind = {"qemu": "vm", "lxc": "lxc"}.get(guest.get("type"))
            if kind is None or guest.get("node") != node["node"]:
                continue
            status = {"status": guest["status"]} if guest.get("status") else {}
            g = CollectedEntity(
                kind=kind,
                external_id=str(guest["vmid"]),
                name=guest.get("name") or "",  # empty: the name it had before
                attributes={"vmid": guest["vmid"], **status},
                unread=True,
            )
            result.entities.append(g)
            result.relations.append(CollectedRelation(g.key, n.key, "runs_on"))
        return result

    def collect(self, source: SourceConfig) -> CollectResult:
        api = self._api(source)
        result = CollectResult()
        try:
            backup_jobs = api.cluster.backup.get() or []
        except Exception as exc:  # noqa: BLE001 - needs Sys.Audit; PVEAuditor has it
            log.warning("Backup jobs unavailable: %s", exc)
            backup_jobs = None  # unknown, not "none"
        try:
            storage_definitions = api.storage.get() or []
        except Exception as exc:  # noqa: BLE001 - only the location of each storage is missing
            log.warning("Storage definitions unavailable: %s", exc)
            storage_definitions = None
        for node in api.nodes.get():
            if node.get("status") == "offline":
                offline = self._offline_node(node, api.cluster.resources.get(type="vm") or [])
                result.entities += offline.entities
                result.relations += offline.relations
                continue
            n = CollectedEntity(
                kind="node",
                external_id=node["node"],
                name=node["node"],
                attributes={
                    "status": node.get("status"),
                    "cpus": node.get("maxcpu"),
                    "memory_bytes": node.get("maxmem"),
                    **self._node_details(api.nodes(node["node"]), storage_definitions),
                },
            )
            result.entities.append(n)
            for kind, endpoint in (("vm", "qemu"), ("lxc", "lxc")):
                for guest in getattr(api.nodes(node["node"]), endpoint).get():
                    vmid = str(guest["vmid"])
                    guest_api = getattr(api.nodes(node["node"]), endpoint)(vmid)
                    config = guest_api.config.get()
                    details = guest_details(kind, config)
                    g = CollectedEntity(
                        kind=kind,
                        external_id=vmid,
                        name=guest.get("name", vmid),
                        attributes={
                            "vmid": guest["vmid"],
                            "status": guest.get("status"),
                            "cores": config.get("cores"),
                            "memory_mb": config.get("memory"),
                            "ostype": config.get("ostype"),
                            "onboot": config.get("onboot"),
                            **self._guest_ips(guest_api, kind, guest.get("status"), config),
                            "net": {k: v for k, v in config.items() if k.startswith("net")},
                            "disks": {d["key"]: d["value"] for d in details["disks"]},
                            "guest": details,
                            "backup_jobs": None
                            if backup_jobs is None
                            else backup_jobs_for(vmid, backup_jobs, node["node"]),
                            "snapshots": self._snapshots(guest_api),
                        },
                    )
                    result.entities.append(g)
                    result.relations.append(CollectedRelation(g.key, n.key, "runs_on"))
        return result
