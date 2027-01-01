from app.collectors.base import Collector, CollectResult
from app.collectors.demo import DemoCollector
from app.collectors.dns import AdGuardCollector, PiholeCollector
from app.collectors.docker import DockerCollector
from app.collectors.linux import LinuxCollector
from app.collectors.monitoring import UptimeKumaCollector
from app.collectors.pbs import PbsCollector
from app.collectors.proxmox import ProxmoxCollector
from app.collectors.proxy import CaddyCollector, NpmCollector, TraefikCollector
from app.collectors.tunnels import CloudflareTunnelCollector

REGISTRY: dict[str, type[Collector]] = {
    c.type: c
    for c in (
        AdGuardCollector,
        CaddyCollector,
        CloudflareTunnelCollector,
        DemoCollector,
        DockerCollector,
        LinuxCollector,
        NpmCollector,
        PbsCollector,
        PiholeCollector,
        ProxmoxCollector,
        TraefikCollector,
        UptimeKumaCollector,
    )
}


def get_collector(source_type: str) -> Collector:
    try:
        return REGISTRY[source_type]()
    except KeyError:
        raise ValueError(f"Unknown source type: {source_type}") from None


__all__ = ["REGISTRY", "CollectResult", "Collector", "get_collector"]
