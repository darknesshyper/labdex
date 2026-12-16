from app.collectors.base import Collector, CollectResult
from app.collectors.demo import DemoCollector
from app.collectors.docker import DockerCollector
from app.collectors.linux import LinuxCollector
from app.collectors.proxmox import ProxmoxCollector

REGISTRY: dict[str, type[Collector]] = {
    c.type: c for c in (DemoCollector, DockerCollector, LinuxCollector, ProxmoxCollector)
}


def get_collector(source_type: str) -> Collector:
    try:
        return REGISTRY[source_type]()
    except KeyError:
        raise ValueError(f"Unknown source type: {source_type}") from None


__all__ = ["REGISTRY", "CollectResult", "Collector", "get_collector"]
