"""Certificates of proxied domains (#76). No test opens a connection."""

import ssl
from datetime import UTC, datetime, timedelta

import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.collectors import certificates
from app.collectors.certificates import add_certificates, describe
from app.collectors.proxy import TraefikCollector, npm_domains
from app.config import SourceConfig
from app.core.analysis.security import domain_findings

EXPIRES = datetime(2027, 3, 1, 10, 0, tzinfo=UTC)


def certificate(*names: str, organization: str | None = "Example CA") -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    attributes = [x509.NameAttribute(NameOID.COMMON_NAME, "R1")]
    if organization:
        attributes.append(x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization))
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([]))
        .issuer_name(x509.Name(attributes))
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(EXPIRES - timedelta(days=90))
        .not_valid_after(EXPIRES)
    )
    if names:
        san = x509.SubjectAlternativeName([x509.DNSName(n) for n in names])
        builder = builder.add_extension(san, critical=False)
    return builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)


def malformed_certificate() -> bytes:
    """Two SAN extensions, which the builder refuses: the second is renamed in the bytes."""
    key = ec.generate_private_key(ec.SECP256R1())
    san = x509.SubjectAlternativeName([x509.DNSName("home.example")])
    other = x509.UnrecognizedExtension(x509.ObjectIdentifier("2.5.29.99"), san.public_bytes())
    der = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([]))
        .issuer_name(x509.Name([]))
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(EXPIRES - timedelta(days=90))
        .not_valid_after(EXPIRES)
        .add_extension(san, critical=False)
        .add_extension(other, critical=False)
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.DER)
    )
    return der.replace(b"\x55\x1d\x63", b"\x55\x1d\x11")


def npm(*names, **host):
    base = {
        "forward_host": "10.0.10.30",
        "forward_port": 80,
        "certificate_id": 3,
        "certificate": {"nice_name": "home", "expires_on": "2027-01-01 10:00:00"},
    }
    return npm_domains([{**base, "domain_names": list(names), **host}])


def tls(result):
    return {e.name: e.attributes["tls"] for e in result.entities}


def test_describe():
    found = describe(certificate("*.home.example", "home.example"), "photos.home.example")
    assert found == {
        "issuer": "Example CA",
        "names": ["*.home.example", "home.example"],
        "covers_domain": True,
        "expires_on": "2027-03-01T10:00:00Z",
    }


@pytest.mark.parametrize(
    ("names", "host", "covered"),
    [
        (["*.home.example"], "a.b.home.example", False),  # a wildcard covers one level
        (["*.home.example"], "home.example", False),
        (["abc.traefik.default"], "home.example", False),
        ([], "home.example", False),
        (["home.example"], "home.example", True),
    ],
)
def test_which_names_a_certificate_covers(names, host, covered):
    assert describe(certificate(*names), host)["covers_domain"] is covered


def test_issuer_without_organization_uses_its_name():
    assert describe(certificate("a.example", organization=None), "a.example")["issuer"] == "R1"


def test_served_certificate_wins_over_what_the_proxy_reports(monkeypatch):
    monkeypatch.setattr(certificates, "fetch", lambda host: certificate(host))
    found = tls(add_certificates(npm("vault.home.example")))["vault.home.example"]
    assert found["expires_on"] == "2027-03-01T10:00:00Z"
    assert found["certificate"] == "home"


def test_only_active_https_domains_without_wildcard_are_asked(monkeypatch):
    asked = []
    monkeypatch.setattr(certificates, "fetch", lambda h: asked.append(h) or certificate(h))
    for result in (
        npm("a.example", "*.b.example"),
        npm("plain.example", certificate_id=0, certificate=None),
        npm("off.example", enabled=False),
    ):
        add_certificates(result)
    assert asked == ["a.example"]


def test_failures_are_named_and_keep_the_reported_date(monkeypatch):
    calls = []

    def fetch(host):
        calls.append(host)
        raise {
            "down.example": TimeoutError("timed out"),
            "old.example": ssl.SSLError("handshake failure"),
            "bad.example": ValueError("no certificate"),
        }[host]

    monkeypatch.setattr(certificates, "fetch", fetch)
    found = tls(add_certificates(npm("down.example", "old.example", "bad.example")))
    assert {k: v["check"] for k, v in found.items()} == {
        "down.example": "unreachable",
        "old.example": "handshake_failed",
        "bad.example": "unreadable",
    }
    assert found["down.example"]["expires_on"] == "2027-01-01 10:00:00"
    assert calls.count("down.example") == 2 and calls.count("old.example") == 1


def test_one_failed_attempt_is_no_failure(monkeypatch):
    attempts = iter([ConnectionResetError(), certificate("a.example")])

    def fetch(host):
        value = next(attempts)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(certificates, "fetch", fetch)
    assert "check" not in tls(add_certificates(npm("a.example")))["a.example"]


@pytest.mark.parametrize("enabled", [True, False])
def test_option_turns_the_check_off(monkeypatch, enabled):
    class Response:
        def __init__(self, data):
            self.data, self.headers = data, {}

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    def get(self, url, **kwargs):
        if url.endswith("/routers"):
            rule = "Host(`a.example`)"
            return Response(
                [{"name": "a", "rule": rule, "service": "a", "tls": {}, "provider": "x"}]
            )
        return Response([])

    asked = []
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(certificates, "fetch", lambda h: asked.append(h) or certificate(h))
    options = {"url": "http://t", "check_certificates": enabled}
    TraefikCollector().collect(SourceConfig(name="t", type="traefik", options=options))
    assert asked == (["a.example"] if enabled else [])


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (15, []),
        (14, ["certificate_expires"]),
        (1, ["certificate_expires"]),
        (0, ["certificate_expired"]),
    ],
)
def test_warning_starts_14_days_before(days, expected):
    attrs = {"tls": {"expires_on": "2027-03-01T10:00:00Z"}}
    found = domain_findings(attrs, EXPIRES - timedelta(days=days))
    assert [f[1] for f in found] == expected


def test_no_warning_without_a_date_or_for_a_disabled_domain():
    past = "2020-01-01 10:00:00"
    assert domain_findings({}, EXPIRES) == []
    assert domain_findings({"tls": {"expires_on": past}, "proxy": {"active": False}}, EXPIRES) == []
    assert domain_findings({"tls": {"expires_on": past}}, EXPIRES)[0][0] == "high"


def test_a_malformed_certificate_does_not_stop_the_scan(monkeypatch):
    served = {
        "bad.home.example": malformed_certificate(),
        "home.example": certificate("home.example"),
    }
    monkeypatch.setattr(certificates, "fetch", served.__getitem__)
    found = tls(add_certificates(npm("bad.home.example", "home.example")))
    assert found["bad.home.example"]["check"] == "unreadable"
    assert found["home.example"]["issuer"] == "Example CA"
