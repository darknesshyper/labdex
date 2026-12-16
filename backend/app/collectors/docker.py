"""Reads a Docker host through a read-only socket proxy (or the local socket)."""

from __future__ import annotations

from typing import Any, ClassVar

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.config import SourceConfig
from app.core.masking import mask_env


class DockerCollector:
    type: ClassVar[str] = "docker"

    def _client(self, source: SourceConfig):
        import docker

        url = source.options.get("url", "unix:///var/run/docker.sock")
        return docker.DockerClient(base_url=url, timeout=10)

    def collect(self, source: SourceConfig) -> CollectResult:
        client = self._client(source)
        info = client.info()
        host_id = info.get("Name") or source.name
        result = CollectResult()
        host = CollectedEntity(
            kind="docker_host",
            external_id=host_id,
            name=host_id,
            attributes={
                "address": source.options.get("address"),
                "docker_version": info.get("ServerVersion"),
                "os": info.get("OperatingSystem"),
                "cpus": info.get("NCPU"),
                "memory_bytes": info.get("MemTotal"),
            },
        )
        result.entities.append(host)
        for c in client.containers.list(all=True):
            entity = container_entity(c.attrs)
            result.entities.append(entity)
            result.relations.append(CollectedRelation(entity.key, host.key, "runs_on"))
        return result

    def test_connection(self, source: SourceConfig) -> bool:
        return bool(self._client(source).ping())


def container_entity(attrs: dict[str, Any]) -> CollectedEntity:
    """Turns `docker inspect` output into an entity. Pure function, easy to test."""
    name = attrs["Name"].lstrip("/")
    config = attrs.get("Config", {})
    host_config = attrs.get("HostConfig", {})
    labels = config.get("Labels") or {}
    ports = []
    for container_port, bindings in (attrs.get("NetworkSettings", {}).get("Ports") or {}).items():
        for b in bindings or []:
            ports.append(f"{b.get('HostIp') or '0.0.0.0'}:{b['HostPort']}->{container_port}")
    mounts = [
        {"type": m.get("Type"), "source": m.get("Source"), "target": m.get("Destination")}
        for m in attrs.get("Mounts", [])
    ]
    env = dict(e.split("=", 1) if "=" in e else (e, "") for e in config.get("Env") or [])
    return CollectedEntity(
        kind="container",
        # The name, not the container ID: IDs change on every recreate.
        external_id=name,
        name=name,
        attributes={
            "image": config.get("Image"),
            "state": attrs.get("State", {}).get("Status"),
            "restart_policy": host_config.get("RestartPolicy", {}).get("Name"),
            "privileged": host_config.get("Privileged", False),
            "ports": sorted(ports),
            "mounts": mounts,
            "networks": sorted((attrs.get("NetworkSettings", {}).get("Networks") or {}).keys()),
            "env": mask_env(env),
            "compose_project": labels.get("com.docker.compose.project"),
            "compose_service": labels.get("com.docker.compose.service"),
            "compose_file": labels.get("com.docker.compose.project.config_files"),
        },
    )
