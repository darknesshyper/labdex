"""What to enter again on a new DNS server, for the runbook of its host (#112)."""

from __future__ import annotations

from typing import Any

from app.core.analysis.diff import VOLATILE_KEYS

# Tables of the runbook, in the order somebody would enter them again: key -> English title.
TABLE_TITLES = {
    "filtering": "Filtering",
    "dns_settings": "DNS settings",
    "groups": "Groups",
    "block_lists": "Blocklists",
    "allow_lists": "Allowlists",
    "domains": "Allowed and denied domains",
    "clients": "Clients",
}
# Which tables each part of the entity fills, to know what is missing when it is unreadable.
PART_TABLES = {
    "filters": ("filtering", "groups", "block_lists", "allow_lists", "domains"),
    "dns_settings": ("dns_settings",),
    "dns_clients": ("clients",),
}


def restore_plan(attributes: dict[str, Any]) -> dict[str, Any]:
    """What to enter again on a new DNS server, for the runbook of its host."""
    filters = attributes.get("filters") or {}
    settings = attributes.get("dns_settings") or {}
    active = filters.get("active")  # Pi-hole and older scans have no such switch
    found = {
        "filtering": None if active is None else [{"key": "filtering_enabled", "value": active}],
        "dns_settings": [{"key": k, "value": v} for k, v in settings.items()],
        "clients": (attributes.get("dns_clients") or {}).get("clients"),
        **{k: filters.get(k) for k in ("groups", "block_lists", "allow_lists", "domains")},
    }
    return {
        "product": attributes.get("product"),
        "tables": [
            {
                "key": key,
                "rows": [
                    {k: v for k, v in row.items() if k not in VOLATILE_KEYS} for row in found[key]
                ],
            }
            for key in TABLE_TITLES
            if found[key]
        ],
        "custom_rules": filters.get("custom_rules"),
        "unreadable": attributes.get("unreadable") or [],
    }


def keep_plan(plan: dict[str, Any], earlier: dict[str, Any]) -> None:
    """Fill what this scan could not read from an earlier plan, and say so in `kept`."""
    known = {t["key"]: t for t in earlier.get("tables") or []}
    tables = {t["key"]: t for t in plan["tables"]}
    plan["kept"] = []
    for part in plan["unreadable"]:
        missing = {k: known[k] for k in PART_TABLES.get(part, ()) if k in known}
        rules = earlier.get("custom_rules") if part == "filters" else None
        if missing or rules:
            tables |= missing
            plan["custom_rules"] = rules or plan["custom_rules"]
            plan["kept"].append(part)
    plan["tables"] = [tables[k] for k in TABLE_TITLES if k in tables]


def unreadable_note(plan: dict[str, Any]) -> str | None:
    if not plan["unreadable"]:
        return None
    note = f"Labdex could not read: {', '.join(plan['unreadable'])}."
    if plan.get("kept"):
        note += f" Shown from an earlier scan: {', '.join(plan['kept'])}."
    return note
