from __future__ import annotations

import difflib
import hashlib
import json
from typing import Any

# Keys that identify an item in a list of objects, so items can be compared one by one.
ITEM_KEYS = ("path", "name", "target", "url", "port")

# Readings that move on their own, such as how full a storage is, when a blocklist was last
# updated, when the last backup ran or whether a service is up. They are stored and shown, but are not a change of the
# homelab. `total_gb` is one of them: on ZFS the size of a storage is used plus free space, which
# moves whenever anything else on the pool grows.
VOLATILE_KEYS = frozenset(
    {
        "used_gb",
        "total_gb",
        "rules_count",
        "updated_on",
        "last_backup_on",
        "restore_on",
        "verify_state",
        "backup_count",
        "backup_bytes",
        "monitor_status",
        "tunnel_status",
    }
)

# The same inside one block of an entity's attributes. A dynamic DHCP lease gets a new expiry
# time with every renewal. After a reboot every container and service has a new start time, and
# Docker hands out the addresses on its networks in the order the containers start.
VOLATILE_BLOCK_KEYS = {
    "dhcp": frozenset({"expires"}),
    "runtime": frozenset({"started_at", "restart_count", "health"}),
    "unit": frozenset({"started_at"}),
    "network": frozenset({"ips"}),
}


def _stable(value: Any, reading: bool = False) -> Any:
    """The value without volatile readings, at any depth. They only occur in the attributes of an
    entity themselves and in rows, the objects of a list: the same key elsewhere is a setting,
    such as an environment variable."""
    if isinstance(value, dict):
        return {k: _stable(v) for k, v in value.items() if not (reading and k in VOLATILE_KEYS)}
    if isinstance(value, list):
        return [_stable(v, reading=True) for v in value]
    return value


def _stable_attributes(attributes: dict[str, Any]) -> dict[str, Any]:
    stable = _stable(attributes, reading=True)
    for block, keys in VOLATILE_BLOCK_KEYS.items():
        if isinstance(stable.get(block), dict):
            stable[block] = {k: v for k, v in stable[block].items() if k not in keys}
    return stable


def attributes_hash(attributes: dict[str, Any]) -> str:
    payload = json.dumps(_stable_attributes(attributes), sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def _item_key(a: list[Any], b: list[Any]) -> str | None:
    """A key that names every item uniquely on both sides, or None."""
    if not all(isinstance(i, dict) for i in a + b):
        return None
    for key in ITEM_KEYS:
        if all(
            all(i.get(key) is not None for i in side)
            and len({str(i[key]) for i in side}) == len(side)
            for side in (a, b)
        ):
            return key
    return None


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def value_diff(a: Any, b: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"old": a, "new": b}
    if isinstance(a, str) and isinstance(b, str) and ("\n" in a or "\n" in b):
        # File contents: a unified diff reads better than two walls of text.
        entry["lines"] = list(
            difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=1)
        )[2:]
    elif isinstance(a, list) and isinstance(b, list):
        old, new = [_dump(v) for v in a], [_dump(v) for v in b]
        entry["added"] = [v for v, d in zip(b, new, strict=True) if d not in old]
        entry["removed"] = [v for v, d in zip(a, old, strict=True) if d not in new]
    return entry


def diff_attributes(
    old: dict[str, Any], new: dict[str, Any], prefix: str = ""
) -> dict[str, dict[str, Any]]:
    """Field diff with dotted paths, e.g. {"image.reference": {old, new}}.

    Nested objects are followed; lists of objects with an identifying key (path, name, ...)
    are compared item by item (`files[/srv/a/compose.yaml].content`); other lists get
    `added`/`removed`, multi-line strings a unified diff in `lines`."""
    if not prefix:  # nested objects come from here and are stable already
        old, new = _stable_attributes(old), _stable_attributes(new)
    changed: dict[str, dict[str, Any]] = {}
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        path = f"{prefix}{key}"
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            changed |= diff_attributes(a, b, prefix=f"{path}.")
        elif isinstance(a, list) and isinstance(b, list) and (k := _item_key(a, b)):
            olds = {str(i[k]): i for i in a}
            news = {str(i[k]): i for i in b}
            for ident in sorted(olds.keys() | news.keys()):
                item_path = f"{path}[{ident}]"
                x, y = olds.get(ident), news.get(ident)
                if x is None or y is None:
                    changed[item_path] = {"old": x, "new": y}
                elif x != y:
                    changed |= diff_attributes(x, y, prefix=f"{item_path}.")
        else:
            changed[path] = value_diff(a, b)
    return changed
