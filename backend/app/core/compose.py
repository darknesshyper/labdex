"""Reads Compose files that the user mounted into the Labdex container, with secrets masked.

The Docker API only tells us *where* a Compose file lives on the host (a label). To read it,
the user mounts that folder read-only into Labdex and tells us how host paths map to
container paths, e.g. {"C:\\Users\\david": "/hostfs/david"} or {"/srv": "/hostfs/srv"}.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from app.core.masking import MASK, is_secret_name, mask_argv, mask_assignment, mask_env, mask_text

MAX_BYTES = 256 * 1024


def _normalize(path: str) -> str:
    """Forward slashes, no doubled or trailing slashes; Windows paths case-insensitive."""
    p = re.sub(r"/+", "/", path.replace("\\", "/")).rstrip("/")
    return p.lower() if len(p) > 1 and p[1] == ":" else p


def map_path(host_path: str, path_map: dict[str, str]) -> Path | None:
    """Translate a host path to where it is mounted inside this container. Longest prefix wins.

    Returns None if no entry matches. Raises OutsideMount if the path leaves the mounted folder
    (`..` or a symlink): the path comes from a container label, which anyone who can start a
    container on that host can set."""
    host = _normalize(host_path)
    original = re.sub(r"/+", "/", host_path.replace("\\", "/"))
    for prefix in sorted(path_map, key=len, reverse=True):
        p = _normalize(prefix)
        if host == p or host.startswith(p + "/"):
            rest = original[len(p) :].lstrip("/")
            root = Path(path_map[prefix]).resolve()
            target = (root / rest).resolve()
            if not target.is_relative_to(root):
                raise OutsideMount(host_path)
            return target
    return None


class OutsideMount(ValueError):
    """A mapped path that points outside its mounted folder."""


# Keys whose list items are NAME=value assignments.
_ASSIGNMENT_KEYS = ("environment", "args", "labels")


# Top-level sections whose keys are names (a service called `keycloak` is not a secret).
_NAMED_SECTIONS = ("services", "networks", "volumes", "configs", "secrets")


def _mask(node: Any, key: str = "", secret: bool = False) -> Any:
    """Mask a parsed Compose file: everything below a secret-looking key, assignments in
    environment/args/labels, secret options in commands and credentials in URLs anywhere."""
    secret = secret or is_secret_name(key)
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in _ASSIGNMENT_KEYS and isinstance(v, dict) and not secret:
                out[k] = mask_env({str(a): "" if b is None else str(b) for a, b in v.items()})
            elif k in _ASSIGNMENT_KEYS and isinstance(v, list) and not secret:
                out[k] = [mask_assignment(str(item)) for item in v]
            else:
                out[k] = _mask(v, str(k), secret)
        return out
    if isinstance(node, list):
        if not secret and node and all(isinstance(v, (str, int, float, bool)) for v in node):
            return mask_argv(node)  # command, entrypoint, healthcheck test
        return [_mask(v, key, secret) for v in node]
    if node in (None, ""):
        return node
    if secret:
        return MASK
    return mask_text(node) if isinstance(node, str) else node


def _mask_document(data: dict[Any, Any]) -> dict[Any, Any]:
    out = {}
    for top, value in data.items():
        if top in _NAMED_SECTIONS and isinstance(value, dict):
            out[top] = {name: _mask(item) for name, item in value.items()}
        else:
            out[top] = _mask(value, str(top))
    return out


def mask_compose(text: str) -> str:
    """Parse, mask every secret-looking value, dump again. Comments are lost; secrets are too."""
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        # A Compose file is a mapping. Anything else (a key file is a valid YAML string) is
        # not stored: it cannot be masked by key.
        raise yaml.YAMLError("not a mapping")
    return yaml.safe_dump(_mask_document(data), sort_keys=False, allow_unicode=True)


def read_compose_file(host_path: str, path_map: dict[str, str]) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": host_path, "content": None, "error": None}
    if not path_map:
        entry["error"] = "no_path_map"
        return entry
    try:
        local = map_path(host_path, path_map)
    except OutsideMount:
        entry["error"] = "outside_mount"
        return entry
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
    except UnicodeDecodeError:
        entry["error"] = "not_utf8"
    except yaml.YAMLError:
        # Never store unparsed text: we could not mask secrets in it.
        entry["error"] = "invalid_yaml"
    except OSError as exc:
        entry["error"] = f"unreadable: {exc.strerror}"
    return entry


def service_blocks(files: list[dict[str, Any]], service: str) -> dict[str, Any]:
    """The part of each (already masked) Compose file that defines one service.

    Projects can span several files (overrides), so every file that mentions the service
    contributes a block, in the order Docker applied them.
    """
    if not any(f.get("content") for f in files):
        errors = {f.get("error") for f in files} - {None}
        return {"blocks": [], "reason": next(iter(errors), "no_file")}
    blocks = []
    for f in files:
        if not f.get("content"):
            continue
        data = yaml.safe_load(f["content"]) or {}
        block = (data.get("services") or {}).get(service)
        if block is not None:
            text = yaml.safe_dump({service: block}, sort_keys=False, allow_unicode=True)
            blocks.append({"path": f["path"], "yaml": text})
    return {"blocks": blocks, "reason": None if blocks else "service_not_found"}
