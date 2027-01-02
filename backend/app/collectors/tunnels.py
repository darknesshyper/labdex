"""Cloudflare Tunnel: what it makes reachable from the internet (#232).

Read from Cloudflare's API with a token that may only read tunnels. One `public_host` entity per
hostname of a tunnel; the matcher later links it to what answers behind it (see
app.core.scan.public). The list of tunnels also has connections with your public IP address and
free-form metadata: none of that is stored.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any, ClassVar
from urllib.parse import quote

import requests

from app.collectors import http
from app.collectors.base import CollectedEntity, CollectResult
from app.collectors.options import SourceOptions, opt, parse, secret
from app.collectors.proxy import split_upstream
from app.config import SourceConfig

API = "https://api.cloudflare.com/client/v4"
PAGE_SIZE = 100
DEFAULT_PORTS = {"ssh": 22, "rdp": 3389, "smb": 445}


def _target(rule: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    """Where a rule of the tunnel leads; None if cloudflared answers it with a status itself."""
    service = str(rule.get("service") or "")
    if not service or service.startswith("http_status:"):
        return None
    target = split_upstream(service)
    scheme, separator, _ = service.partition("://")
    if not separator:  # unix:/run/app.sock, hello_world, bastion
        target |= {"host": None, "port": None}
    elif target["host"] and target["port"] is None:
        target["port"] = DEFAULT_PORTS.get(scheme)
    if rule.get("path"):
        target["path"] = str(rule["path"])
    # Set for the whole tunnel, it counts for every rule without its own.
    for request in (rule.get("originRequest"), config.get("originRequest")):
        if host_header := (request or {}).get("httpHostHeader"):
            target["host_header"] = str(host_header)
            break
    return target


def _needs_login(rule: dict[str, Any], config: dict[str, Any]) -> bool:
    """Whether cloudflared itself refuses requests that did not pass Cloudflare Access."""
    for request in (rule.get("originRequest"), config.get("originRequest")):
        if access := (request or {}).get("access"):
            return bool(access.get("required"))
    return False


def public_hosts(tunnel: dict[str, Any], config: dict[str, Any]) -> list[CollectedEntity]:
    hosts: dict[str, CollectedEntity] = {}

    def add(hostname: str, **attributes: Any) -> CollectedEntity:
        return hosts.setdefault(
            hostname,
            CollectedEntity(
                kind="public_host",
                external_id=f"{tunnel['id']}/{hostname}",
                name=f"* ({tunnel['name']})" if hostname == "*" else hostname,
                attributes={
                    "public_via": "cloudflare_tunnel",
                    "tunnel": tunnel["name"],
                    "tunnel_status": tunnel.get("status"),
                    "targets": [],
                    **attributes,
                },
            ),
        )

    rules = config.get("ingress") or []
    if not rules and tunnel.get("config_src") == "local":
        # Its rules are in a file next to cloudflared. Say so: it may well open something.
        add("*", rules_unknown=True)
    taken: list[str] = []  # names that no later rule gets to see: the first match counts
    for rule in rules:
        # The last rule has no hostname: it takes every name whose DNS record leads to the tunnel.
        hostname = str(rule.get("hostname") or "*").lower()
        if any(fnmatchcase(hostname, name) for name in taken):
            continue
        target = _target(rule, config)
        excluded = [n for n in taken if hostname.startswith("*.") and n.endswith(hostname[1:])]
        if not rule.get("path"):
            taken.append(hostname)
        if target is None:
            continue
        if excluded:
            target["excluded"] = excluded
        host = add(hostname, login_required=True)
        host.attributes["targets"].append(target)
        # One path without a login is enough to get in.
        host.attributes["login_required"] &= _needs_login(rule, config)
    for host in hosts.values():
        targets = host.attributes["targets"]
        columns = [c for c in ("path", "host_header", "excluded") if any(c in t for t in targets)]
        host.attributes["targets"] = [
            {key: t.get(key) for key in ("url", "host", "port", *columns)} for t in targets
        ]
    return list(hosts.values())


def _config(session: requests.Session, url: str) -> dict[str, Any]:
    try:
        answer = http.get_json(session, f"{url}/configurations")
    except requests.HTTPError as err:
        if err.response is not None and err.response.status_code == 404:
            return {}  # this tunnel was never configured at Cloudflare
        raise
    return (answer.get("result") or {}).get("config") or {}


class CloudflareTunnelOptions(SourceOptions):
    account_id: str = opt(placeholder="0123456789abcdef0123456789abcdef")
    api_token: str = secret()


class CloudflareTunnelCollector:
    type: ClassVar[str] = "cloudflare_tunnel"
    Options: ClassVar[type[SourceOptions]] = CloudflareTunnelOptions

    def collect(self, source: SourceConfig) -> CollectResult:
        o: Any = parse(CloudflareTunnelOptions, source)
        session = requests.Session()
        session.headers["Authorization"] = f"Bearer {o.api_token.strip()}"
        base = f"{API}/accounts/{quote(o.account_id.strip(), safe='')}/cfd_tunnel"

        tunnels: list[dict[str, Any]] = []
        page = 1
        while True:
            params = {"is_deleted": "false", "per_page": PAGE_SIZE, "page": page}
            found = http.get_json(session, base, params=params).get("result") or []
            tunnels += found
            if len(found) < PAGE_SIZE:
                break
            page += 1

        entities: list[CollectedEntity] = []
        for tunnel in tunnels:
            entities += public_hosts(tunnel, _config(session, f"{base}/{quote(tunnel['id'])}"))
        return CollectResult(entities=entities)
