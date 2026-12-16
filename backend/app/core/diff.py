from __future__ import annotations

import hashlib
import json
from typing import Any


def attributes_hash(attributes: dict[str, Any]) -> str:
    payload = json.dumps(attributes, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def diff_attributes(
    old: dict[str, Any], new: dict[str, Any], prefix: str = ""
) -> dict[str, dict[str, Any]]:
    """Field diff with dotted paths for nested sections, e.g. {"image.reference": {old, new}}."""
    changed: dict[str, dict[str, Any]] = {}
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        path = f"{prefix}{key}"
        if isinstance(a, dict) and isinstance(b, dict):
            changed |= diff_attributes(a, b, prefix=f"{path}.")
        elif a != b:
            changed[path] = {"old": a, "new": b}
    return changed
