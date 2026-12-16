"""Reads a Proxmox VE cluster. An API token with the PVEAuditor role is enough."""

from __future__ import annotations

import ipaddress
import logging
import re
from typing import Any, ClassVar

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.config import SourceConfig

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


class ProxmoxCollector:
    type: ClassVar[str] = "proxmox"

    def _api(self, source: SourceConfig):
        from proxmoxer import ProxmoxAPI

        o = source.options
        return ProxmoxAPI(
            o["host"],
            user=o["user"],
            token_name=o["token_name"],
            token_value=o["token_value"],
            verify_ssl=o.get("verify_ssl", True),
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

    def collect(self, source: SourceConfig) -> CollectResult:
        api = self._api(source)
        result = CollectResult()
        for node in api.nodes.get():
            n = CollectedEntity(
                kind="node",
                external_id=node["node"],
                name=node["node"],
                attributes={
                    "status": node.get("status"),
                    "cpus": node.get("maxcpu"),
                    "memory_bytes": node.get("maxmem"),
                },
            )
            result.entities.append(n)
            for kind, endpoint in (("vm", "qemu"), ("lxc", "lxc")):
                for guest in getattr(api.nodes(node["node"]), endpoint).get():
                    vmid = str(guest["vmid"])
                    guest_api = getattr(api.nodes(node["node"]), endpoint)(vmid)
                    config = guest_api.config.get()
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
                            "disks": {
                                k: v
                                for k, v in config.items()
                                if k.startswith(("scsi", "virtio", "sata", "ide", "rootfs", "mp"))
                            },
                        },
                    )
                    result.entities.append(g)
                    result.relations.append(CollectedRelation(g.key, n.key, "runs_on"))
        return result

    def test_connection(self, source: SourceConfig) -> bool:
        return bool(self._api(source).version.get())
