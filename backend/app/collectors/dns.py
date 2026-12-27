"""DNS servers: AdGuard Home and Pi-hole.

Local DNS records (rewrites, custom records, CNAMEs) become `dns_record` entities, one per name;
DHCP leases become `dhcp_lease` entities, one per MAC address. The matcher later links both to
the host, VM or LXC that owns the address (see app.core.scan.names).

The server itself becomes one `dns_server` entity with its lists, rules and settings (see
app.collectors.dns_settings).
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Callable
from typing import Any, ClassVar
from urllib.parse import urlsplit

import requests

from app.collectors import http
from app.collectors.base import CollectedEntity, CollectResult
from app.collectors.dns_settings import (
    adguard_clients,
    adguard_filters,
    adguard_settings,
    pihole_filters,
    pihole_settings,
)
from app.collectors.options import SourceOptions, UrlAuthOptions, opt, optional_secret, parse
from app.config import SourceConfig

log = logging.getLogger(__name__)


def _record_type(answer: str) -> str:
    try:
        return "AAAA" if ipaddress.ip_address(answer).version == 6 else "A"
    except ValueError:
        return "CNAME"


def dns_records(server: str, pairs: list[tuple[str, str]]) -> list[CollectedEntity]:
    """(name, answer) pairs -> one entity per name; a name can have several answers."""
    by_name: dict[str, list[str]] = {}
    for name, answer in pairs:
        name, answer = name.strip().lower().rstrip("."), answer.strip().rstrip(".")
        if not name or not answer:
            continue
        answers = by_name.setdefault(name, [])
        if answer not in answers:
            answers.append(answer)
    return [
        CollectedEntity(
            kind="dns_record",
            external_id=name,
            name=name,
            attributes={
                "dns": {
                    "server": server,
                    "types": sorted({_record_type(a) for a in answers}),
                    "answers": answers,
                }
            },
        )
        for name, answers in sorted(by_name.items())
    ]


def dhcp_leases(server: str, leases: list[dict[str, Any]]) -> list[CollectedEntity]:
    """Leases with keys ip, mac, hostname, static, expires -> one entity per MAC (or IP)."""
    result: dict[str, CollectedEntity] = {}
    for lease in leases:
        ip, mac = (lease.get("ip") or "").strip(), (lease.get("mac") or "").strip().lower()
        if not ip and not mac:
            continue
        key = mac or ip
        hostname = (lease.get("hostname") or "").strip()
        entity = CollectedEntity(
            kind="dhcp_lease",
            external_id=key,
            name=hostname if hostname and hostname != "*" else ip or mac,
            attributes={
                "dhcp": {
                    "server": server,
                    "ip": ip or None,
                    "mac": mac or None,
                    "hostname": hostname if hostname != "*" else None,
                    "static": bool(lease.get("static")),
                    "expires": lease.get("expires") or None,
                }
            },
        )
        # A static lease wins over a dynamic one for the same device.
        if key not in result or entity.attributes["dhcp"]["static"]:
            result[key] = entity
    return [result[k] for k in sorted(result)]


def dns_server(
    source: SourceConfig, product: str, url: str, parts: dict[str, Callable[[], Any]]
) -> CollectedEntity:
    """The server itself. A part that cannot be read (older version, no permission) is left out
    and named in `unreadable`; records and leases are worth keeping without it."""
    attributes: dict[str, Any] = {"product": product, "address": urlsplit(url).hostname}
    unreadable = []
    for name, read in parts.items():
        try:
            attributes[name] = read()
        except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
            log.warning("%s: %s unavailable: %s", source.name, name, exc.__class__.__name__)
            unreadable.append(name)
    if unreadable:
        attributes["unreadable"] = unreadable
    return CollectedEntity(
        kind="dns_server", external_id=source.name, name=source.name, attributes=attributes
    )


# --- AdGuard Home ----------------------------------------------------------------------------


def adguard_result(rewrites: list[dict], dhcp: dict | None) -> CollectResult:
    entities = dns_records(
        "adguard_home", [(r.get("domain") or "", r.get("answer") or "") for r in rewrites or []]
    )
    if dhcp and dhcp.get("enabled", True):
        leases = [
            *({**lease, "static": False} for lease in dhcp.get("leases") or []),
            *({**lease, "static": True} for lease in dhcp.get("static_leases") or []),
        ]
        entities += dhcp_leases("adguard_home", leases)
    return CollectResult(entities=entities)


class AdGuardOptions(UrlAuthOptions):
    url: str = opt(placeholder="http://10.0.10.2:3000")


class PiholeOptions(SourceOptions):
    url: str = opt(placeholder="http://10.0.10.3")
    password: str | None = optional_secret()
    verify_ssl: bool = True


class AdGuardCollector:
    """AdGuard Home. Uses the web UI account (basic auth); the API has no read-only role, so give
    Labdex its own user if you can and keep the URL on a trusted network."""

    type: ClassVar[str] = "adguard_home"
    Options: ClassVar[type[SourceOptions]] = AdGuardOptions

    def _session(self, source: SourceConfig) -> tuple[requests.Session, str]:
        o = parse(AdGuardOptions, source)
        return http.session(o, basic_auth=True), http.base_url(o)

    def collect(self, source: SourceConfig) -> CollectResult:
        s, base = self._session(source)
        rewrites = http.get_json(s, f"{base}/control/rewrite/list")
        try:
            dhcp = http.get_json(s, f"{base}/control/dhcp/status")
        except requests.HTTPError:  # DHCP off or not available on this platform
            dhcp = None
        result = adguard_result(rewrites, dhcp)

        def get(path: str) -> dict:
            return http.get_json(s, f"{base}/control/{path}")

        parts = {
            "filters": lambda: adguard_filters(get("filtering/status")),
            "dns_settings": lambda: adguard_settings(get("dns_info")),
            "dns_clients": lambda: {"clients": adguard_clients(get("clients"))},
        }
        result.entities.append(dns_server(source, "AdGuard Home", base, parts))
        return result


# --- Pi-hole ---------------------------------------------------------------------------------


def _config_list(data: dict, key: str) -> list[str]:
    """/api/config/dns/<key> -> the list, whatever level of nesting this version returns."""
    value: Any = data.get("config", data)
    for part in ("dns", key):
        if isinstance(value, dict):
            value = value.get(part, value)
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def pihole_result(hosts: list[str], cnames: list[str], leases: list[dict] | None) -> CollectResult:
    pairs = []
    for line in hosts:  # "10.0.10.30 nas.lan nas"
        ip, *names = line.split()
        pairs += [(n, ip) for n in names]
    for line in cnames:  # "photos.lan,nas.lan[,ttl]"
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            pairs.append((parts[0], parts[1]))
    entities = dns_records("pihole", pairs)
    if leases:
        entities += dhcp_leases(
            "pihole",
            [
                {
                    "ip": lease.get("ip"),
                    "mac": lease.get("hwaddr"),
                    "hostname": lease.get("name"),
                    "expires": lease.get("expires") or None,  # 0 = static/infinite
                    "static": not lease.get("expires"),
                }
                for lease in leases
            ],
        )
    return CollectResult(entities=entities)


class PiholeCollector:
    """Pi-hole v6. Use an app password (Settings > Web interface / API); Labdex only reads."""

    type: ClassVar[str] = "pihole"
    Options: ClassVar[type[SourceOptions]] = PiholeOptions

    def _login(self, source: SourceConfig) -> tuple[requests.Session, str]:
        o = parse(PiholeOptions, source)
        s, base = http.session(o), http.base_url(o)
        password = o.password
        if password:
            r = s.post(f"{base}/api/auth", json={"password": password}, timeout=http.TIMEOUT)
            r.raise_for_status()
            session = r.json().get("session") or {}
            if not session.get("valid"):
                raise RuntimeError("Pi-hole login failed: check the app password")
            if session.get("sid"):
                s.headers["X-FTL-SID"] = session["sid"]
        return s, base

    def _logout(self, s: requests.Session, base: str) -> None:
        # Pi-hole allows only a few sessions at once; free ours again.
        if "X-FTL-SID" in s.headers:
            try:
                s.delete(f"{base}/api/auth", timeout=http.TIMEOUT)
            except requests.RequestException:
                pass

    def collect(self, source: SourceConfig) -> CollectResult:
        s, base = self._login(source)
        try:
            hosts = _config_list(http.get_json(s, f"{base}/api/config/dns/hosts"), "hosts")
            cnames = _config_list(
                http.get_json(s, f"{base}/api/config/dns/cnameRecords"), "cnameRecords"
            )
            try:
                leases = http.get_json(s, f"{base}/api/dhcp/leases").get("leases")
            except requests.HTTPError:
                leases = None

            def get(path: str, key: str) -> Any:
                return http.get_json(s, f"{base}/api/{path}")[key]

            parts = {
                "filters": lambda: pihole_filters(
                    get("lists", "lists"), get("domains", "domains"), get("groups", "groups")
                ),
                "dns_settings": lambda: pihole_settings(get("config/dns", "config")["dns"]),
            }
            server = dns_server(source, "Pi-hole", base, parts)
        finally:
            self._logout(s, base)
        result = pihole_result(hosts, cnames, leases)
        result.entities.append(server)
        return result
