from __future__ import annotations

import hashlib
import json
from typing import Any


def attributes_hash(attributes: dict[str, Any]) -> str:
    payload = json.dumps(attributes, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def diff_attributes(old: dict[str, Any], new: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Top-level field diff: {field: {"old": ..., "new": ...}} for every changed field."""
    changed = {}
    for key in sorted(old.keys() | new.keys()):
        if old.get(key) != new.get(key):
            changed[key] = {"old": old.get(key), "new": new.get(key)}
    return changed
