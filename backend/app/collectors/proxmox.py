"""Reads a Proxmox VE cluster. An API token with the PVEAuditor role is enough."""

from __future__ import annotations

from typing import ClassVar

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.config import SourceConfig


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
                    config = getattr(api.nodes(node["node"]), endpoint)(vmid).config.get()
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
