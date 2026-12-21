"""Settings of a DNS server (AdGuard Home, Pi-hole) that a rebuild needs besides its records:
blocklists, own rules, upstream servers and clients (#112).

How many rules a list has and when it was last updated changes on its own; those two keys are
stored but are not a change (`VOLATILE_KEYS` in app.core.diff).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.diff import VOLATILE_KEYS
from app.core.masking import mask_text

# Every scan stores the rules again, so a file-sized rule set is cut.
MAX_RULES = 256 * 1024

ADGUARD_SETTINGS = (
    "protection_enabled", "upstream_dns", "upstream_dns_file", "upstream_mode", "fallback_dns",
    "bootstrap_dns", "local_ptr_upstreams", "use_private_ptr_resolvers", "dnssec_enabled",
    "edns_cs_enabled", "disable_ipv6", "blocking_mode", "blocking_ipv4", "blocking_ipv6",
    "cache_enabled", "cache_size", "cache_ttl_min", "cache_ttl_max", "cache_optimistic",
    "ratelimit", "ratelimit_whitelist",
)  # fmt: skip
PIHOLE_SETTINGS = (
    "upstreams", "revServers", "domain", "dnssec", "domainNeeded", "expandHosts", "bogusPriv",
    "interface", "listeningMode", "blocking", "cache", "rateLimit", "specialDomains",
)  # fmt: skip


def _mask(value: Any) -> Any:
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, list):
        return [_mask(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask(v) for k, v in value.items()}
    return value


def _settings(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: _mask(data[k]) for k in keys if data.get(k) not in (None, "", [], {})}


def rules_text(rules: list[str]) -> str | None:
    """The custom rules in their order, one per line."""
    text = mask_text("\n".join(rules)).strip("\n")
    if len(data := text.encode()) > MAX_RULES:
        # Only whole lines: half a rule would block something else.
        kept = data[:MAX_RULES].decode(errors="ignore").split("\n")[:-1]
        missing = text.count("\n") + 1 - len(kept)
        text = "\n".join([*kept, f"! Labdex: {missing} more lines not stored"])
    return text or None


def adguard_filters(status: dict[str, Any]) -> dict[str, Any]:
    """`/control/filtering/status`"""

    def lists(key: str) -> list[dict[str, Any]]:
        return [
            {
                "name": _mask(f.get("name")),
                "url": mask_text(f.get("url") or ""),
                "active": bool(f.get("enabled")),
                "rules_count": f.get("rules_count"),
                "updated_on": f.get("last_updated") or None,
            }
            for f in status.get(key) or []
        ]

    return {
        "active": bool(status.get("enabled")),
        "block_lists": lists("filters"),
        "allow_lists": lists("whitelist_filters"),
        "custom_rules": rules_text(status.get("user_rules") or []),
    }


def adguard_settings(info: dict[str, Any]) -> dict[str, Any]:
    """`/control/dns_info`"""
    return _settings(info, ADGUARD_SETTINGS)


def adguard_clients(data: dict[str, Any]) -> list[dict[str, Any]]:
    """`/control/clients`: only clients somebody set up, not the ones AdGuard discovered."""
    return [
        {
            "name": _mask(c.get("name")),
            "ids": c.get("ids") or [],
            "own_settings": not c.get("use_global_settings", True),
            "filtering": bool(c.get("filtering_enabled")),
            "parental": bool(c.get("parental_enabled")),
            "safe_browsing": bool(c.get("safebrowsing_enabled")),
            "own_blocked_services": not c.get("use_global_blocked_services", True),
            "blocked_services": []
            if c.get("use_global_blocked_services", True)
            else c.get("blocked_services") or [],
            "upstreams": _mask(c.get("upstreams") or []),
            "tags": c.get("tags") or [],
        }
        for c in sorted(data.get("clients") or [], key=lambda c: str(c.get("name")))
    ]


def pihole_filters(
    lists: list[dict[str, Any]], domains: list[dict[str, Any]], groups: list[dict[str, Any]]
) -> dict[str, Any]:
    """`/api/lists`, `/api/domains` and `/api/groups`; group ids become names."""
    names = {g.get("id"): _mask(g.get("name")) for g in groups}

    def group_names(item: dict[str, Any]) -> list[str]:
        return sorted(str(names.get(i, i)) for i in item.get("groups") or [])

    def comment(item: dict[str, Any]) -> str | None:
        return mask_text(item.get("comment") or "") or None

    def rows(kind: str) -> list[dict[str, Any]]:
        return [
            {
                "url": mask_text(entry.get("address") or ""),
                "active": bool(entry.get("enabled")),
                "groups": group_names(entry),
                "comment": comment(entry),
                "rules_count": entry.get("number"),
                "updated_on": datetime.fromtimestamp(entry["date_updated"], UTC).isoformat()
                if entry.get("date_updated")
                else None,
            }
            for entry in sorted(lists, key=lambda i: str(i.get("address")))
            if entry.get("type", "block") == kind
        ]

    return {
        "block_lists": rows("block"),
        "allow_lists": rows("allow"),
        "domains": [
            {
                "name": d.get("domain"),
                "action": d.get("type"),
                "kind": d.get("kind"),
                "active": bool(d.get("enabled")),
                "groups": group_names(d),
                "comment": comment(d),
            }
            for d in sorted(domains, key=lambda d: (str(d.get("type")), str(d.get("domain"))))
        ],
        "groups": [
            {"name": _mask(g.get("name")), "active": bool(g.get("enabled")), "comment": comment(g)}
            for g in sorted(groups, key=lambda g: str(g.get("name")))
        ],
    }


def pihole_settings(config: dict[str, Any]) -> dict[str, Any]:
    """The `dns` part of `/api/config/dns`"""
    return _settings(config, PIHOLE_SETTINGS)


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
