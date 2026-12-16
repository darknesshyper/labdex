"""Reads Compose files that the user mounted into the Labdex container, with secrets masked.

The Docker API only tells us *where* a Compose file lives on the host (a label). To read it,
the user mounts that folder read-only into Labdex and tells us how host paths map to
container paths, e.g. {"C:\\Users\\david": "/hostfs/david"} or {"/srv": "/hostfs/srv"}.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from app.collectors.base import CollectedEntity, CollectedRelation
from app.core.masking import MASK, SECRET_PATTERN, mask_env

MAX_BYTES = 256 * 1024


def _normalize(path: str) -> str:
    """Forward slashes, no trailing slash; Windows paths compared case-insensitively."""
    p = path.replace("\\", "/").rstrip("/")
    return p.lower() if len(p) > 1 and p[1] == ":" else p


def map_path(host_path: str, path_map: dict[str, str]) -> Path | None:
    """Translate a host path to where it is mounted inside this container. Longest prefix wins."""
    host = _normalize(host_path)
    original = host_path.replace("\\", "/")
    for prefix in sorted(path_map, key=len, reverse=True):
        p = _normalize(prefix)
        if host == p or host.startswith(p + "/"):
            rest = original[len(p) :].lstrip("/")
            return Path(PurePosixPath(path_map[prefix]) / rest)
    return None


def _mask(node: Any, key: str = "") -> Any:
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in ("environment", "args") and isinstance(v, dict):
                out[k] = mask_env({str(a): "" if b is None else str(b) for a, b in v.items()})
            elif k in ("environment", "args") and isinstance(v, list):
                out[k] = [_mask_assignment(str(item)) for item in v]
            else:
                out[k] = _mask(v, str(k))
        return out
    if isinstance(node, list):
        return [_mask(v, key) for v in node]
    if SECRET_PATTERN.search(key) and node not in (None, ""):
        return MASK
    return node


def _mask_assignment(item: str) -> str:
    name, sep, value = item.partition("=")
    return f"{name}={MASK}" if sep and value and SECRET_PATTERN.search(name) else item


def mask_compose(text: str) -> str:
    """Parse, mask every secret-looking value, dump again. Comments are lost; secrets are too."""
    data = yaml.safe_load(text)
    return yaml.safe_dump(_mask(data), sort_keys=False, allow_unicode=True)


def read_compose_file(host_path: str, path_map: dict[str, str]) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": host_path, "content": None, "error": None}
    local = map_path(host_path, path_map)
    if local is None:
        entry["error"] = "not_mounted"
        return entry
    try:
        if local.stat().st_size > MAX_BYTES:
            entry["error"] = "too_large"
            return entry
        entry["content"] = mask_compose(local.read_text(encoding="utf-8"))
    except FileNotFoundError:
        entry["error"] = "not_found"
    except yaml.YAMLError:
        # Never store unparsed text: we could not mask secrets in it.
        entry["error"] = "invalid_yaml"
    except OSError as exc:
        entry["error"] = f"unreadable: {exc.strerror}"
    return entry


def compose_projects(
    containers: list[CollectedEntity], path_map: dict[str, str]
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
                    "files": [read_compose_file(f, path_map) for f in files],
                },
            )
        relations.append(CollectedRelation(c.key, projects[name].key, "member_of"))
    return list(projects.values()), relations
