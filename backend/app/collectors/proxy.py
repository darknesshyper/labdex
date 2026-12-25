"""Reverse proxies: Traefik, Nginx Proxy Manager and Caddy.

Each collector turns the proxy's configuration into one `domain` entity per hostname. The
upstreams stay as URLs here; the matcher later links them to the container, service or guest
that actually answers (see app.core.upstreams).
"""

from __future__ import annotations

import ipaddress
import re
from fnmatch import fnmatch
from typing import Any, ClassVar
from urllib.parse import urlsplit, urlunsplit

import requests

from app.collectors import http
from app.collectors.base import CollectedEntity, CollectResult
from app.collectors.certificates import add_certificates
from app.collectors.options import SourceOptions, UrlAuthOptions, opt, parse, secret
from app.config import SourceConfig
from app.core.masking import MASK


def _mask_userinfo(url: str) -> str:
    """'http://alice:secret@host:8080' -> 'http://alice:********@host:8080'; secrets are never stored."""
    if "@" not in url:
        return url
    raw = url if "://" in url else f"//{url}"
    try:
        parts = urlsplit(raw)
    except ValueError:
        return re.sub(r"(//|^)[^/@]*@", rf"\1{MASK}@", url)
    if parts.password is None:
        return url
    netloc = f"{parts.username}:{MASK}@{parts.netloc.rsplit('@', 1)[1]}"
    masked = urlunsplit(parts._replace(netloc=netloc))
    return masked if "://" in url else masked.removeprefix("//")


def host_port(host: str, port: int | str) -> str:
    """'2001:db8::5', 8080 -> '[2001:db8::5]:8080'; names and IPv4 stay as they are."""
    try:
        if ipaddress.ip_address(host.strip("[]")).version == 6:
            return f"[{host.strip('[]')}]:{port}"
    except ValueError:
        pass
    return f"{host}:{port}"


def split_upstream(url: str) -> dict[str, Any]:
    """'http://immich:2283' or 'immich:2283' -> {'url', 'host', 'port'}; default ports by scheme."""
    url = _mask_userinfo(url)
    if "{" in url:  # Caddy placeholders resolve per request; nothing to match statically
        return {"url": url, "host": None, "port": None}
    raw = url if "://" in url else f"//{url}"
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:  # placeholders like {upstream}, unix sockets, garbage
        return {"url": url, "host": None, "port": None}
    if port is None and parts.scheme in ("http", "https"):
        port = 443 if parts.scheme == "https" else 80
    return {"url": url, "host": parts.hostname, "port": port}


class _Domains:
    """Collects attributes per hostname; several routers or routes may serve the same host."""

    def __init__(self, proxy_type: str):
        self.proxy_type = proxy_type
        self.items: dict[str, dict[str, Any]] = {}

    def add(self, host: str, *, upstreams: list[str], tls: dict[str, Any], **proxy: Any) -> None:
        host = host.strip().lower()
        if not host:
            return
        entry = self.items.setdefault(
            host,
            {"proxy": {"type": self.proxy_type, "upstreams": []}, "tls": {"https": False}},
        )
        for key, value in proxy.items():
            if isinstance(value, list):
                merged = entry["proxy"].setdefault(key, [])
                merged += [v for v in value if v not in merged]
            elif value is not None:
                entry["proxy"].setdefault(key, value)
        known = {u["url"] for u in entry["proxy"]["upstreams"]}
        for upstream in map(split_upstream, upstreams):
            if upstream["url"] not in known:
                entry["proxy"]["upstreams"].append(upstream)
                known.add(upstream["url"])
        entry["tls"]["https"] = entry["tls"]["https"] or bool(tls.get("https"))
        for key, value in tls.items():
            if key != "https" and value is not None:
                entry["tls"].setdefault(key, value)

    def result(self) -> CollectResult:
        return CollectResult(
            entities=[
                CollectedEntity(kind="domain", external_id=host, name=host, attributes=attrs)
                for host, attrs in sorted(self.items.items())
            ]
        )


def _get_pages(session: requests.Session, url: str, max_pages: int = 1000) -> list:
    """Traefik pages list endpoints (100 items by default) and names the next page in
    X-Next-Page. Any failing page fails the whole call, so no partial inventory is stored."""
    items: list = []
    page = 1
    for _ in range(max_pages):
        r = session.get(url, params={"page": page, "per_page": 100}, timeout=http.TIMEOUT)
        r.raise_for_status()
        items += r.json() or []
        next_page = r.headers.get("X-Next-Page", "")
        if not next_page.isdigit() or int(next_page) <= page:
            return items
        page = int(next_page)
    raise RuntimeError(f"{url}: more than {max_pages} pages")


# --- Traefik -------------------------------------------------------------------------------

HOST_RULE = re.compile(r"\bHost\(([^)]*)\)")


def _negated_spans(rule: str) -> list[tuple[int, int]]:
    """Index ranges of `!Host(...)` and `!( ... )` groups: hosts in there are excluded, not served."""
    spans = []
    for m in re.finditer(r"!\s*(?:Host\s*)?\(", rule):
        depth, end, quote, escaped = 0, len(rule), "", False
        for i in range(m.end() - 1, len(rule)):
            c = rule[i]
            if escaped:  # character after a backslash inside a "..." Go string literal
                escaped = False
            elif quote:  # parentheses inside `...` or "..." arguments do not count
                if quote == '"' and c == "\\":
                    escaped = True
                elif c == quote:
                    quote = ""
            elif c in '`"':
                quote = c
            elif c in "()":
                depth += 1 if c == "(" else -1
                if depth == 0:
                    end = i
                    break
        spans.append((m.start(), end))
    return spans


def hosts_from_rule(rule: str) -> list[str]:
    """'Host(`a.example`) || Host("b.example", `c.example`)' -> all three. HostRegexp and
    negated matchers (`!Host(...)`) are skipped."""
    rule = rule or ""
    negated = _negated_spans(rule)
    return [
        h
        for m in HOST_RULE.finditer(rule)
        if not any(start <= m.start() <= end for start, end in negated)
        for quoted in re.findall(r"`([^`]+)`|\"([^\"]+)\"", m.group(1))
        for h in quoted  # backtick or double-quote group; the other one is empty
        if h
    ]


def traefik_domains(routers: list[dict], services: list[dict]) -> CollectResult:
    servers = {
        s["name"]: [srv["url"] for srv in (s.get("loadBalancer") or {}).get("servers") or []]
        for s in services
    }
    domains = _Domains("traefik")
    for r in routers:
        service = r.get("service", "")
        provider = r.get("provider", "")
        if "@" not in service and provider:
            service = f"{service}@{provider}"
        if provider == "internal" or service.endswith("@internal"):
            continue  # dashboard, API, redirect-only routers
        # Names only: the settings of a middleware can hold password hashes and are never read.
        middlewares = r.get("middlewares") or []
        for host in hosts_from_rule(r.get("rule", "")):
            # Left out when there are none, so existing domains do not show up as changed.
            extra: dict[str, Any] = {"middlewares": middlewares} if middlewares else {}
            domains.add(
                host,
                upstreams=servers.get(service, []),
                # `tls=true` without further settings arrives as an empty object.
                tls={"https": r.get("tls") is not None},
                router=r.get("name"),
                service=service,
                entry_points=r.get("entryPoints") or [],
                **extra,
            )
    return domains.result()


class TraefikOptions(UrlAuthOptions):
    check_certificates: bool = True


class NpmOptions(SourceOptions):
    url: str = opt(placeholder="http://10.0.10.21:81")
    email: str
    password: str = secret()
    verify_ssl: bool = True
    check_certificates: bool = True


class CaddyOptions(UrlAuthOptions):
    url: str = opt(placeholder="http://10.0.10.21:2019")
    check_certificates: bool = True


class TraefikCollector:
    """Reads Traefik's API (`api.insecure` or behind basic auth). Read-only by design."""

    type: ClassVar[str] = "traefik"
    Options: ClassVar[type[SourceOptions]] = TraefikOptions

    def collect(self, source: SourceConfig) -> CollectResult:
        o = parse(TraefikOptions, source)
        base = http.base_url(o)
        s = http.session(o, basic_auth=True)
        result = traefik_domains(
            _get_pages(s, f"{base}/api/http/routers"), _get_pages(s, f"{base}/api/http/services")
        )
        return add_certificates(result) if o.check_certificates else result


# --- Nginx Proxy Manager -------------------------------------------------------------------


def npm_domains(proxy_hosts: list[dict]) -> CollectResult:
    domains = _Domains("nginx_proxy_manager")
    for h in proxy_hosts:
        cert = h.get("certificate") or {}
        # The default target plus custom locations (e.g. /api to another backend).
        upstreams = [
            f"{t.get('forward_scheme') or 'http'}://{host_port(t['forward_host'], t['forward_port'])}"
            for t in [h, *(h.get("locations") or [])]
            if t.get("forward_host") and t.get("forward_port")
        ]
        for host in h.get("domain_names") or []:
            domains.add(
                host,
                upstreams=upstreams,
                tls={
                    "https": bool(h.get("certificate_id")),
                    "certificate": cert.get("nice_name"),
                    "provider": cert.get("provider"),
                    "expires_on": cert.get("expires_on"),
                    "forced": bool(h.get("ssl_forced")),
                },
                active=bool(h.get("enabled", True)),
            )
    return domains.result()


class NpmCollector:
    """Nginx Proxy Manager. Use a dedicated user with item visibility 'All Items' and only 'View'
    on proxy hosts and certificates; the API has no read-only token of its own."""

    type: ClassVar[str] = "nginx_proxy_manager"
    Options: ClassVar[type[SourceOptions]] = NpmOptions

    def _login(self, source: SourceConfig) -> tuple[requests.Session, str]:
        o = parse(NpmOptions, source)
        base = http.base_url(o)
        s = http.session(o)
        r = s.post(
            f"{base}/api/tokens",
            json={"identity": o.email, "secret": o.password},
            timeout=http.TIMEOUT,
        )
        r.raise_for_status()
        token = r.json().get("token")
        if not token:
            raise RuntimeError("NPM login needs a second factor; use an account without 2FA")
        s.headers["Authorization"] = f"Bearer {token}"
        return s, base

    def collect(self, source: SourceConfig) -> CollectResult:
        s, base = self._login(source)
        result = npm_domains(http.get_json(s, f"{base}/api/nginx/proxy-hosts?expand=certificate"))
        return add_certificates(result) if parse(NpmOptions, source).check_certificates else result


# --- Caddy ---------------------------------------------------------------------------------


def _caddy_upstreams(handlers: list[dict]) -> list[str]:
    """Upstreams of this route's own handlers; subroutes are walked with their own host scope."""
    return [
        u["dial"]
        for h in handlers or []
        if h.get("handler") == "reverse_proxy"
        for u in h.get("upstreams") or []
        if u.get("dial")
    ]


def _caddy_hosts(route: dict) -> list[str]:
    return [h for m in route.get("match") or [] for h in m.get("host") or []]


def _caddy_walk(
    domains: _Domains, routes: list[dict], hosts: list[str] | None, tls: bool, server: str
) -> None:
    """`hosts` is the scope set by enclosing host matchers: None means unrestricted, an empty
    list means no host can reach this point."""
    for route in routes or []:
        own = _caddy_hosts(route)
        # A nested host matcher narrows the parent's hosts; it cannot add hosts the parent rejects.
        if not own:
            route_hosts = hosts
        elif hosts is None:
            route_hosts = own
        else:
            route_hosts = [h for h in own if any(fnmatch(h, p) for p in hosts)]
        if route_hosts == []:
            continue
        upstreams = _caddy_upstreams(route.get("handle"))
        for host in (route_hosts or []) if upstreams else []:
            if "*" not in host:
                domains.add(host, upstreams=upstreams, tls={"https": tls}, server=server)
        # Caddyfile site blocks nest host matchers inside subroutes.
        for h in route.get("handle") or []:
            if h.get("handler") == "subroute":
                _caddy_walk(domains, h.get("routes"), route_hosts, tls, server)


def caddy_domains(config: dict) -> CollectResult:
    domains = _Domains("caddy")
    servers = (((config or {}).get("apps") or {}).get("http") or {}).get("servers") or {}
    for name, server in servers.items():
        tls = any(addr.endswith(":443") for addr in server.get("listen") or [])
        _caddy_walk(domains, server.get("routes"), None, tls, name)
    return domains.result()


class CaddyCollector:
    """Reads Caddy's admin API (`GET /config/`). That API can also change the config, so only
    expose it on a private network; Labdex only ever sends GET."""

    type: ClassVar[str] = "caddy"
    Options: ClassVar[type[SourceOptions]] = CaddyOptions

    def collect(self, source: SourceConfig) -> CollectResult:
        o = parse(CaddyOptions, source)
        result = caddy_domains(
            http.get_json(http.session(o, basic_auth=True), f"{http.base_url(o)}/config/")
        )
        return add_certificates(result) if o.check_certificates else result
