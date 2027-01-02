"""Programs Labdex recognizes by the image of a container or the name of a systemd unit."""

from __future__ import annotations

from typing import Any

from app.kinds import Kind

DNS_SERVERS = {"adguardhome", "pihole", "pihole-ftl"}
# Image or unit name -> proxy type of the domains it serves.
PROXIES = {
    "traefik": "traefik",
    "caddy": "caddy",
    "nginx-proxy-manager": "nginx_proxy_manager",
}


def image_name(reference: str) -> str:
    """The last part of an image name: "ghcr.io/acme/app:1.2" -> "app"."""
    return reference.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]


def program(kind: str, attributes: dict[str, Any]) -> str:
    """The name of what a container or service runs; empty for anything else."""
    if kind == Kind.CONTAINER:
        return image_name((attributes.get("image") or {}).get("reference") or "")
    if kind == Kind.SERVICE:
        unit = (attributes.get("unit") or {}).get("name") or ""
        return unit.removesuffix(".service").lower()
    return ""
