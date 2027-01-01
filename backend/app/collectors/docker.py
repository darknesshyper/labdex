"""Reads a Docker host through a read-only socket proxy (or the local socket)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, ClassVar

import requests
import yaml
from pydantic import model_validator

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.collectors.http import TIMEOUT
from app.collectors.options import SourceOptions, opt, optional_secret, parse
from app.compose_files import mask_compose, read_compose_file
from app.config import HttpAddress, SourceConfig
from app.masking import mask_argv, mask_env

log = logging.getLogger(__name__)


class DockerOptions(SourceOptions):
    url: str = opt(
        "unix:///var/run/docker.sock", required=True, placeholder="tcp://10.0.10.21:2375"
    )
    address: str | None = opt(None, placeholder="10.0.10.21")
    # Compose files: from a folder mounted into Labdex, or from the agent on another host.
    path_map: dict[str, str] | None = None
    agent_url: HttpAddress | None = opt(None, placeholder="http://10.0.10.21:8010")
    agent_token: str | None = optional_secret()
    # Look for newer versions of the images in their registries (app/core/scan/updates.py).
    check_updates: bool = False

    @model_validator(mode="after")
    def _one_way_to_the_files(self) -> DockerOptions:
        if self.agent_url and not self.agent_token:
            raise ValueError("agent_url needs agent_token")
        if self.agent_token and not self.agent_url:
            raise ValueError("agent_token needs agent_url")
        if self.agent_url and self.path_map:
            raise ValueError("use either path_map or agent_url, not both")
        return self


class AgentFiles:
    """Compose files of a host Labdex does not run on, from the agent there (app/agent.py)."""

    def __init__(self, url: str, token: str) -> None:
        self._url = f"{url.rstrip('/')}/api/compose-file"
        self._session = requests.Session()
        self._session.headers["Authorization"] = f"Bearer {token}"

    def read(self, host_path: str) -> dict[str, Any]:
        """Raises if the agent does not answer: an empty file would look like a removed one."""
        try:
            r = self._session.get(self._url, params={"path": host_path}, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise RuntimeError(f"The Labdex agent (agent_url) does not answer: {exc}") from None
        if r.status_code == 401:
            raise RuntimeError("The Labdex agent refused the agent_token (401)")
        if r.status_code != 200:
            raise RuntimeError(f"No Labdex agent at agent_url: it answered with {r.status_code}")
        try:
            data = r.json()
        except ValueError:
            data = None
        answer = data if isinstance(data, dict) else {}
        content, error = answer.get("content"), answer.get("error")
        # The agent sends either the file or the reason why not.
        valid = isinstance(content if error is None else error, str)
        if not valid:
            raise RuntimeError("No Labdex agent at agent_url: it answered with something else")
        if error is not None:
            return {"path": host_path, "content": None, "error": error}
        try:
            # Already masked there, but perhaps by an older version than this one.
            return {"path": host_path, "content": mask_compose(content), "error": None}
        except yaml.YAMLError:
            return {"path": host_path, "content": None, "error": "invalid_yaml"}


class DockerCollector:
    type: ClassVar[str] = "docker"
    Options: ClassVar[type[SourceOptions]] = DockerOptions

    def _client(self, source: SourceConfig):
        import docker

        return docker.DockerClient(base_url=parse(DockerOptions, source).url, timeout=10)

    def collect(self, source: SourceConfig) -> CollectResult:
        o = parse(DockerOptions, source)
        client = self._client(source)
        info = client.info()
        host_id = info.get("Name") or source.name
        result = CollectResult()
        host = CollectedEntity(
            kind="docker_host",
            external_id=host_id,
            name=host_id,
            attributes={
                "address": o.address,
                "docker_version": info.get("ServerVersion"),
                "os": info.get("OperatingSystem"),
                "cpus": info.get("NCPU"),
                "memory_bytes": info.get("MemTotal"),
            },
        )
        result.entities.append(host)

        images: dict[str, dict[str, Any] | None] = {}
        containers = []
        for c in client.containers.list(all=True):
            if is_ignored(c.attrs):
                continue
            image_id = c.attrs.get("Image", "")
            if image_id not in images:
                images[image_id] = _image_attrs(client, image_id)
            entity = container_entity(c.attrs, images[image_id])
            containers.append((entity, c.attrs))
            result.entities.append(entity)
            result.relations.append(CollectedRelation(entity.key, host.key, "runs_on"))
        result.relations += compose_dependencies(containers)
        if o.agent_url:
            read = AgentFiles(o.agent_url, o.agent_token).read
        else:
            read = lambda path: read_compose_file(path, o.path_map or {})
        projects, memberships = compose_projects([e for e, _ in containers], read)
        result.entities += projects
        result.relations += memberships
        return result


def _image_attrs(client, image_id: str) -> dict[str, Any] | None:
    """Image inspect needs IMAGES=1 on the socket proxy. Without it we still work, just less."""
    from docker.errors import DockerException

    try:
        return client.images.get(image_id).attrs
    except DockerException as exc:
        log.warning("Cannot inspect image %s: %s", image_id[:19], exc)
        return None


def _env(items: list[str] | None) -> dict[str, str]:
    return dict(e.split("=", 1) if "=" in e else (e, "") for e in items or [])


def _devices(host_config: dict[str, Any]) -> list[str]:
    devices = []
    for device in host_config.get("Devices") or []:
        if isinstance(device, str):
            devices.append(device)
        elif isinstance(device, dict) and device.get("PathOnHost"):
            host = device["PathOnHost"]
            container = device.get("PathInContainer") or host
            permissions = device.get("CgroupPermissions")
            suffix = f":{permissions}" if permissions and permissions != "rwm" else ""
            devices.append(f"{host}:{container}{suffix}")
    return sorted(devices)


def container_entity(attrs: dict[str, Any], image: dict[str, Any] | None = None) -> CollectedEntity:
    """Turns `docker inspect` output into an entity. Pure function, easy to test.

    Attributes are grouped into sections; the UI shows one block per section.
    """
    name = attrs["Name"].lstrip("/")
    config = attrs.get("Config") or {}
    host_config = attrs.get("HostConfig") or {}
    state = attrs.get("State") or {}
    labels = config.get("Labels") or {}
    image_config = (image or {}).get("Config") or {}

    # Only variables the user set: drop those that come unchanged from the image.
    image_env = _env(image_config.get("Env"))
    env = {k: v for k, v in _env(config.get("Env")).items() if image_env.get(k) != v}

    ports = []
    for container_port, bindings in (
        (attrs.get("NetworkSettings") or {}).get("Ports") or {}
    ).items():
        for b in bindings or []:
            ports.append(f"{b.get('HostIp') or '0.0.0.0'}:{b['HostPort']}->{container_port}")
    exposed_only = sorted(
        p for p, b in ((attrs.get("NetworkSettings") or {}).get("Ports") or {}).items() if not b
    )

    volumes, binds = [], []
    for m in attrs.get("Mounts") or []:
        entry = {"target": m.get("Destination"), "read_only": not m.get("RW", True)}
        if m.get("Type") == "volume":
            volumes.append({"name": m.get("Name"), **entry})
        else:
            binds.append({"source": m.get("Source"), **entry})

    # One image can have several: from two registries, or because its tag was pushed again.
    digests = sorted((image or {}).get("RepoDigests") or [])
    cmd = config.get("Cmd")
    entrypoint = config.get("Entrypoint")
    nano_cpus = host_config.get("NanoCpus") or 0
    devices = _devices(host_config)
    cap_add = sorted(host_config.get("CapAdd") or [])

    return CollectedEntity(
        kind="container",
        # The name, not the container ID: IDs change on every recreate.
        external_id=name,
        name=name,
        attributes={
            # Only present when set, so existing containers don't all show up as changed.
            **({"docs": docs} if (docs := docs_from_labels(labels)) else {}),
            "image": {
                "reference": config.get("Image"),
                "digest": ((image or {}).get("RepoDigests") or [None])[0],
                **({"digests": digests} if len(digests) > 1 else {}),
                "created": (image or {}).get("Created"),
            },
            "runtime": {
                "state": state.get("Status"),
                "health": (state.get("Health") or {}).get("Status"),
                "started_at": state.get("StartedAt"),
                "restart_policy": (host_config.get("RestartPolicy") or {}).get("Name"),
                "restart_count": attrs.get("RestartCount"),
                "user": config.get("User") or None,
                # Only when overridden; the image default is not interesting.
                "command": mask_argv(cmd) if cmd != image_config.get("Cmd") else None,
                "entrypoint": (
                    mask_argv(entrypoint) if entrypoint != image_config.get("Entrypoint") else None
                ),
                "privileged": host_config.get("Privileged", False),
                # Only present when set, for the same reason as `docs`.
                **({"devices": devices} if devices else {}),
                **({"cap_add": cap_add} if cap_add else {}),
                "memory_limit_bytes": host_config.get("Memory") or None,
                "cpu_limit": nano_cpus / 1e9 if nano_cpus else None,
            },
            "network": {
                "ports": sorted(ports),
                "exposed_only": exposed_only,
                "networks": sorted((attrs.get("NetworkSettings") or {}).get("Networks") or {}),
                # Bridge IPs; reverse proxies on the same network often point at these.
                "ips": sorted(
                    {
                        n.get("IPAddress")
                        for n in (
                            (attrs.get("NetworkSettings") or {}).get("Networks") or {}
                        ).values()
                        if n and n.get("IPAddress")
                    }
                ),
            },
            "storage": {"volumes": volumes, "binds": binds},
            "config": {
                "env": mask_env(env),
                "env_filtered": image is not None,
            },
            "compose": {
                "project": labels.get("com.docker.compose.project"),
                "service": labels.get("com.docker.compose.service"),
                "file": labels.get("com.docker.compose.project.config_files"),
                "working_dir": labels.get("com.docker.compose.project.working_dir"),
                "depends_on": parse_depends_on(labels.get("com.docker.compose.depends_on")),
            },
        },
    )


LABEL_PREFIX = "labdex."


def docs_from_labels(labels: dict[str, str]) -> dict[str, str]:
    """`labdex.description=...` etc. become a "docs" section (#88). Secret-looking keys are masked."""
    docs = {
        key[len(LABEL_PREFIX) :]: str(value).strip()
        for key, value in labels.items()
        if key.startswith(LABEL_PREFIX) and key != f"{LABEL_PREFIX}ignore" and str(value).strip()
    }
    return mask_env({k: v for k, v in docs.items() if k})


def is_ignored(attrs: dict[str, Any]) -> bool:
    """`labdex.ignore=true` hides a container from Labdex."""
    labels = (attrs.get("Config") or {}).get("Labels") or {}
    return str(labels.get(f"{LABEL_PREFIX}ignore", "")).strip().lower() in {"1", "true", "yes"}


def parse_depends_on(label: str | None) -> list[str]:
    """`db:service_started:false,redis:service_healthy:true` -> ["db", "redis"]"""
    if not label:
        return []
    return sorted({part.split(":", 1)[0] for part in label.split(",") if part})


def compose_dependencies(
    containers: list[tuple[CollectedEntity, dict[str, Any]]],
) -> list[CollectedRelation]:
    by_service: dict[tuple[str, str], CollectedEntity] = {}
    for entity, _ in containers:
        compose = entity.attributes["compose"]
        if compose["project"] and compose["service"]:
            by_service[(compose["project"], compose["service"])] = entity
    relations = []
    for entity, _ in containers:
        compose = entity.attributes["compose"]
        for dep in compose["depends_on"]:
            target = by_service.get((compose["project"], dep))
            if target:
                relations.append(CollectedRelation(entity.key, target.key, "depends_on"))
    return relations


def compose_projects(
    containers: list[CollectedEntity], read_file: Callable[[str], dict[str, Any]]
) -> tuple[list[CollectedEntity], list[CollectedRelation]]:
    """One entity per Compose project with its (masked) files; containers are member_of it."""
    projects: dict[str, CollectedEntity] = {}
    relations = []
    for c in containers:
        compose = c.attributes.get("compose") or {}
        name = compose.get("project")
        if not name:
            continue
        if name not in projects:
            files = [f.strip() for f in (compose.get("file") or "").split(",") if f.strip()]
            projects[name] = CollectedEntity(
                kind="compose_project",
                external_id=name,
                name=name,
                attributes={
                    "working_dir": compose.get("working_dir"),
                    "files": [read_file(f) for f in files],
                },
            )
        relations.append(CollectedRelation(c.key, projects[name].key, "member_of"))
    return list(projects.values()), relations
