"""Masks an answer once more before it leaves for an AI assistant (app/api/mcp_routes.py).

Secrets are masked before they are stored, but a scan keeps what the rules of its time left. The
rules get better with new versions, so an old scan, a change recorded right after an update or a
runbook kept since then can hold a value that would be masked today.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from app.compose_files import mask_compose
from app.core.analysis.diff import value_diff
from app.masking import MASK, is_secret_name, mask_argv, mask_text

_ITEM = re.compile(r"\[(.*)\]")  # files[/srv/app/compose.yaml].content
# A switch of an EFI disk in Proxmox, in the middle of a list of options that is worth reading.
_NO_SECRET = re.compile(r"pre-enrolled-keys(?==[01]\b)")


def _is_secret(name: str) -> bool:
    return is_secret_name(name) and not name.upper().endswith(("FILE", "PATH", "DIR"))


def _text(text: str, name: str, file: str) -> str:
    if file.lower().endswith((".yml", ".yaml")):
        try:
            if name == "content":
                return mask_compose(text)
            if name == "yaml":  # the block of one service, which may be called `keycloak`
                document = yaml.safe_dump({"services": yaml.safe_load(text)}, sort_keys=False)
                services = yaml.safe_load(mask_compose(document))["services"]
                return yaml.safe_dump(services, sort_keys=False, allow_unicode=True)
        except yaml.YAMLError:
            pass  # not from a Compose file as Labdex stores it
    return mask_text(_NO_SECRET.sub("\0", text)).replace("\0", "pre-enrolled-keys")


def _changed(path: str, entry: Any) -> Any:
    """One field of a change: its name is in the path, and everything else follows from the old
    and the new value."""
    if not isinstance(entry, dict) or not {"old", "new"} <= entry.keys():
        return remask(entry, path)
    item = _ITEM.search(path)
    # Without the block it is in: `env.DB_PW`, `labels.app.token`, `files[...].content`.
    name = _ITEM.sub("", path).split(".", 1)[-1]
    old, new = (remask(entry[side], name, item[1] if item else "") for side in ("old", "new"))
    return value_diff(old, new) if entry.keys() > {"old", "new"} else {"old": old, "new": new}


def _row(row: Any, name: str, file: str) -> Any:
    """An item of a list. Its `key` says which finding, task or option it is, while a variable
    or label that is called `key` is no row and holds a secret."""
    masked = remask(row, name, file)
    if isinstance(row, dict) and isinstance(row.get("key"), str):
        masked["key"] = mask_text(row["key"])
    return masked


def remask(value: Any, name: str = "", file: str = "") -> Any:
    """The value with every secret in it masked by today's rules: below a name that looks like
    one, and in any text. What is masked already stays as it is."""
    if isinstance(value, dict):
        file = str(value.get("path") or file)
        return {
            k: {path: _changed(path, entry) for path, entry in v.items()}
            if k == "diff" and isinstance(v, dict)
            else remask(v, str(k), file)
            for k, v in value.items()
        }
    if isinstance(value, list):
        if value and not _is_secret(name) and all(isinstance(v, str) for v in value):
            return mask_argv(value)  # may be a command: an option and its value are two items
        return [_row(v, name, file) for v in value]
    if not isinstance(value, str) or value == "":
        return value  # numbers are counts and sizes: variables and options are stored as text
    return MASK if _is_secret(name) else _text(value, name, file)
