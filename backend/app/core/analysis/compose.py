"""The part of a stored Compose file that defines one service."""

from __future__ import annotations

from typing import Any

import yaml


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
        services = data.get("services")
        block = services.get(service) if isinstance(services, dict) else None
        if block is not None:
            text = yaml.safe_dump({service: block}, sort_keys=False, allow_unicode=True)
            blocks.append({"path": f["path"], "yaml": text})
    return {"blocks": blocks, "reason": None if blocks else "service_not_found"}
