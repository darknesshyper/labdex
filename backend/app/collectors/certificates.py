"""The certificate each proxied domain really serves: issuer, names and expiry (#76).

A TLS handshake with the domain on port 443, the way a browser starts a visit; nothing is
requested after it. The certificate is not verified, because an expired or self-signed one is
exactly what should show up here.
"""

from __future__ import annotations

import logging
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from cryptography import x509
from cryptography.x509.oid import ExtensionOID, NameOID

from app.collectors.base import CollectResult

log = logging.getLogger(__name__)

TIMEOUT = 5
WORKERS = 16

# What parsing a certificate can raise; one odd server must not stop the scan of its proxy.
MALFORMED = (
    ValueError,
    x509.DuplicateExtension,
    x509.InvalidVersion,
    x509.UnsupportedGeneralNameType,
)


def fetch(host: str) -> bytes:
    """The certificate `host` presents, DER encoded. Raises OSError, or ValueError without one."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with (
        socket.create_connection((host, 443), timeout=TIMEOUT) as sock,
        context.wrap_socket(sock, server_hostname=host) as tls,
    ):
        der = tls.getpeercert(binary_form=True)
    if not der:
        raise ValueError("no certificate")
    return der


def _covers(names: list[str], host: str) -> bool:
    parent = host.partition(".")[2]
    return any(n in (host, f"*.{parent}") for n in names)


def describe(der: bytes, host: str) -> dict[str, Any]:
    cert = x509.load_der_x509_certificate(der)

    def name(subject: x509.Name, *oids: x509.ObjectIdentifier) -> str | None:
        found = (subject.get_attributes_for_oid(oid) for oid in oids)
        return next((str(attrs[0].value) for attrs in found if attrs), None)

    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        names = [n.lower() for n in san.get_values_for_type(x509.DNSName)]
    except x509.ExtensionNotFound:
        names = []
    return {
        "issuer": name(cert.issuer, NameOID.ORGANIZATION_NAME, NameOID.COMMON_NAME),
        "names": sorted(names),
        "covers_domain": _covers(names, host),
        "expires_on": cert.not_valid_after_utc.isoformat().replace("+00:00", "Z"),
    }


def _check(host: str) -> dict[str, Any]:
    for attempt in (1, 2):  # one lost packet should not look like a change of the homelab
        try:
            return describe(fetch(host), host)
        except ssl.SSLError as exc:
            log.warning("Certificate of %s: %s", host, exc)
            return {"check": "handshake_failed"}
        except OSError as exc:
            log.warning("Certificate of %s, attempt %s: %s", host, attempt, exc)
        except MALFORMED as exc:
            log.warning("Certificate of %s: %s", host, exc)
            return {"check": "unreadable"}
    return {"check": "unreachable"}


def add_certificates(result: CollectResult) -> CollectResult:
    """Adds what the handshake showed to the `tls` part of every HTTPS domain. The date the
    proxy itself reports (NPM) stays if the domain cannot be reached from here."""
    domains = [
        e
        for e in result.entities
        if e.kind == "domain"
        and e.attributes["tls"].get("https")
        and e.attributes["proxy"].get("active", True)
        and "*" not in e.name
    ]
    if domains:
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(domains))) as pool:
            for entity, found in zip(
                domains, pool.map(_check, [e.name for e in domains]), strict=True
            ):
                entity.attributes["tls"].update(found)
    return result
