"""Uptime Kuma: which services somebody already watches (#103).

Read from its Prometheus endpoint `/metrics`, the only part of Uptime Kuma an API key opens. It
lists every active monitor with its address and status; paused monitors are not in it.
"""

from __future__ import annotations

import ipaddress
import re
from collections import Counter
from typing import Any, ClassVar
from urllib.parse import urlsplit

from app.collectors import http
from app.collectors.base import CollectedEntity, CollectResult
from app.collectors.options import SourceOptions, opt, optional_secret, parse
from app.config import SourceConfig
from app.core.masking import mask_text, mask_url

STATUS = {0: "down", 1: "up", 2: "pending", 3: "maintenance"}
# Which field of the form a monitor type uses. The others can hold a leftover from before the
# type was changed. Types in neither set have no address in the metrics.
URL_TYPES = {"http", "keyword", "json-query", "real-browser", "websocket-upgrade"}
HOST_TYPES = {"ping", "tailscale-ping"}
HOST_PORT_TYPES = {"port", "steam", "gamedig", "mqtt", "radius", "snmp", "smtp", "sip-options"}

_SAMPLE = re.compile(r"^monitor_status\{(?P<labels>.*)\}\s+(?P<value>\S+)", re.MULTILINE)
_LABEL = re.compile(r'(?P<name>[A-Za-z_]\w*)="(?P<value>(?:[^"\\]|\\.)*)"')
_ESCAPE = re.compile(r"\\(.)")


def parse_samples(text: str) -> list[tuple[dict[str, str], str]]:
    """The labels and the value of every `monitor_status{...} 1` line."""

    def unescape(value: str) -> str:
        return _ESCAPE.sub(lambda m: "\n" if m[1] == "n" else m[1], value)

    return [
        ({m["name"]: unescape(m["value"]) for m in _LABEL.finditer(s["labels"])}, s["value"])
        for s in _SAMPLE.finditer(text)
    ]


def _target(labels: dict[str, str]) -> str | None:
    """What a monitor watches: a URL, `host:port` or a host. Unused fields read "null"."""

    def field(name: str) -> str | None:
        value = labels.get(name, "").strip()
        return None if value in ("", "null", "undefined") else value

    kind, url, host = labels.get("monitor_type"), field("monitor_url"), field("monitor_hostname")
    if kind in URL_TYPES:
        # "https://" is what the empty form field holds.
        return mask_url(url) if url and url.rstrip("/:") not in ("http", "https") else None
    if not host or kind not in HOST_TYPES | HOST_PORT_TYPES:
        return None
    host = mask_url(host)
    if host.startswith("[") and host.endswith("]"):  # IPv6 as in a URL
        host = host[1:-1]
    port = field("monitor_port") if kind in HOST_PORT_TYPES else None
    if port is None:
        return host
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _status(value: str) -> str | None:
    try:
        return STATUS.get(int(float(value)))
    except (ValueError, OverflowError):
        return None


def monitor_entities(samples: list[tuple[dict[str, str], str]]) -> list[CollectedEntity]:
    monitors = [
        (mask_text(labels.get("monitor_name") or "?"), labels, value)
        for labels, value in samples
        if labels.get("monitor_type") != "group"  # only sums up the monitors in it
    ]
    names = Counter(name for name, _, _ in monitors)
    entities: dict[str, CollectedEntity] = {}
    for name, labels, value in monitors:
        kind, target = labels.get("monitor_type"), _target(labels)
        # The name and not the id: version 1 has no ids, so an update to version 2 would turn
        # every monitor into a new one.
        external_id = name
        if names[name] > 1:
            external_id += f" ({labels.get('monitor_id') or f'{kind} {target or ""}'.strip()})"
        base, number = external_id, 2
        while external_id in entities:
            external_id, number = f"{base} {number}", number + 1
        entities[external_id] = CollectedEntity(
            kind="monitor",
            external_id=external_id,
            name=name,
            attributes={
                "monitor_type": kind,
                "monitored_address": target,
                "monitor_status": _status(value),
            },
        )
    return list(entities.values())


def host_and_port(target: str | None) -> tuple[str | None, int | None]:
    """The address in a target; the port of a URL without one follows from its scheme."""
    if not target:
        return None, None
    try:
        # An IPv6 address alone: urlsplit takes its last group for a port.
        return str(ipaddress.ip_address(target)), None
    except ValueError:
        pass
    try:
        parts = urlsplit(target if "://" in target else f"//{target}")
        default = {"http": 80, "https": 443}.get(parts.scheme)
        return parts.hostname, parts.port or default
    except ValueError:
        return None, None


class UptimeKumaOptions(SourceOptions):
    url: str = opt(placeholder="http://10.0.10.21:3001")
    api_key: str | None = optional_secret()
    verify_ssl: bool = True


class UptimeKumaCollector:
    type: ClassVar[str] = "uptime_kuma"
    Options: ClassVar[type[SourceOptions]] = UptimeKumaOptions

    def collect(self, source: SourceConfig) -> CollectResult:
        o: Any = parse(UptimeKumaOptions, source)
        session = http.session(o)
        if o.api_key:
            session.auth = ("", o.api_key)  # Uptime Kuma wants the key as password, no user
        r = session.get(f"{http.base_url(o)}/metrics", timeout=http.TIMEOUT)
        r.raise_for_status()
        if "monitor_status" not in r.text:
            raise RuntimeError("No Uptime Kuma at this address: /metrics lists no monitor_status")
        monitors = monitor_entities(parse_samples(r.text))
        if not monitors:
            # Also the first seconds after a restart. As an error, the last data is kept.
            raise RuntimeError("Uptime Kuma reports no monitors yet, scan again in a minute")
        return CollectResult(entities=monitors)
