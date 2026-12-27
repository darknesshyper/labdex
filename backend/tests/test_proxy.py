from app.collectors.base import CollectedEntity
from app.collectors.proxy import (
    _get_pages,
    caddy_domains,
    hosts_from_rule,
    npm_domains,
    split_upstream,
    traefik_domains,
)
from app.core.scan.matcher import match
from app.core.scan.upstreams import _published_ports, _service_ports


def _by_host(result):
    return {e.external_id: e.attributes for e in result.entities}


def test_split_upstream():
    assert split_upstream("http://immich:2283") == {
        "url": "http://immich:2283",
        "host": "immich",
        "port": 2283,
    }
    assert split_upstream("https://nas.lan")["port"] == 443
    assert split_upstream("10.0.0.5:8080")["host"] == "10.0.0.5"
    assert split_upstream("{http.request.host}:80")["host"] is None


def test_hosts_from_rule():
    rule = "Host(`a.example`) || (Host(`b.example`, `c.example`) && PathPrefix(`/x`))"
    assert hosts_from_rule(rule) == ["a.example", "b.example", "c.example"]
    assert hosts_from_rule("HostRegexp(`{sub:[a-z]+}.example`)") == []
    assert hosts_from_rule('Host("d.example")') == ["d.example"]
    assert hosts_from_rule("!(Path(`/)`) || Host(`private.example`))") == []
    assert hosts_from_rule(r'!(Path("/\"))") || Host("private.example"))') == []
    assert hosts_from_rule("PathPrefix(`/`) && !Host(`private.example`)") == []
    assert hosts_from_rule("Host(`a.example`) && !(Host(`b.example`) || Host(`c.example`))") == [
        "a.example"
    ]


TRAEFIK_ROUTERS = [
    {
        "name": "immich@docker",
        "provider": "docker",
        "rule": "Host(`photos.home.example`)",
        "service": "immich",
        "entryPoints": ["websecure"],
        "middlewares": ["auth@file", "ratelimit@file"],
        "tls": {"certResolver": "le"},
    },
    {
        "name": "immich-http@docker",
        "provider": "docker",
        "rule": "Host(`photos.home.example`)",
        "service": "immich",
        "entryPoints": ["web"],
        "middlewares": ["auth@file", "compress@docker"],
    },
    {
        "name": "api@internal",
        "provider": "internal",
        "rule": "Host(`traefik.home.example`)",
        "service": "api@internal",
    },
    {
        "name": "nas@file",
        "provider": "file",
        "rule": "Host(`nas.home.example`)",
        "service": "nas@file",
        "entryPoints": ["websecure"],
        "tls": {},
    },
]
TRAEFIK_SERVICES = [
    {"name": "immich@docker", "loadBalancer": {"servers": [{"url": "http://172.18.0.5:2283"}]}},
    {"name": "nas@file", "loadBalancer": {"servers": [{"url": "http://10.0.10.50:5000"}]}},
    {"name": "api@internal"},
]


def test_traefik_merges_routers_per_host_and_skips_internal():
    domains = _by_host(traefik_domains(TRAEFIK_ROUTERS, TRAEFIK_SERVICES))
    assert set(domains) == {"photos.home.example", "nas.home.example"}
    photos = domains["photos.home.example"]
    assert photos["proxy"]["type"] == "traefik"
    assert photos["proxy"]["entry_points"] == ["websecure", "web"]
    # Both routers list auth@file; the merged list keeps the first router's order and adds new names.
    assert photos["proxy"]["middlewares"] == ["auth@file", "ratelimit@file", "compress@docker"]
    assert [u["url"] for u in photos["proxy"]["upstreams"]] == ["http://172.18.0.5:2283"]
    assert photos["tls"]["https"] is True
    assert domains["nas.home.example"]["tls"]["https"] is True  # tls: {} is HTTPS with defaults
    # A router without middlewares leaves the field out, so existing domains are not marked changed.
    assert "middlewares" not in domains["nas.home.example"]["proxy"]


def test_traefik_middlewares_are_names_only_and_omitted_when_empty():
    def router(name, host, middlewares):
        return {
            "name": name,
            "provider": "file",
            "rule": f"Host(`{host}`)",
            "service": name,
            "entryPoints": ["websecure"],
            "middlewares": middlewares,
            "tls": {},
        }

    routers = [
        router("gate@file", "gate.home.example", ["auth@file"]),
        router("empty@file", "empty.home.example", []),
        {
            "name": "plain@file",
            "provider": "file",
            "rule": "Host(`plain.home.example`)",
            "service": "plain@file",
            "entryPoints": ["websecure"],
            "tls": {},
        },
    ]
    services = [
        {"name": "gate@file", "loadBalancer": {"servers": [{"url": "http://gate:80"}]}},
        {"name": "empty@file", "loadBalancer": {"servers": [{"url": "http://empty:80"}]}},
        {"name": "plain@file", "loadBalancer": {"servers": [{"url": "http://plain:80"}]}},
    ]
    domains = _by_host(traefik_domains(routers, services))
    assert domains["gate.home.example"]["proxy"]["middlewares"] == ["auth@file"]
    assert "middlewares" not in domains["empty.home.example"]["proxy"]
    assert "middlewares" not in domains["plain.home.example"]["proxy"]


def test_npm_one_domain_per_name_with_certificate():
    hosts = [
        {
            "domain_names": ["vault.home.example", "pw.home.example"],
            "forward_scheme": "http",
            "forward_host": "vaultwarden",
            "forward_port": 80,
            "certificate_id": 3,
            "ssl_forced": True,
            "enabled": True,
            "certificate": {
                "nice_name": "vault.home.example",
                "provider": "letsencrypt",
                "expires_on": "2027-03-01 10:00:00",
            },
        }
    ]
    domains = _by_host(npm_domains(hosts))
    assert set(domains) == {"vault.home.example", "pw.home.example"}
    vault = domains["vault.home.example"]
    assert vault["proxy"]["upstreams"][0] == {
        "url": "http://vaultwarden:80",
        "host": "vaultwarden",
        "port": 80,
    }
    assert vault["tls"] == {
        "https": True,
        "certificate": "vault.home.example",
        "provider": "letsencrypt",
        "expires_on": "2027-03-01 10:00:00",
        "forced": True,
    }


def test_caddy_reads_caddyfile_style_subroutes():
    # Shape produced by `caddy adapt` for: photos.home.example { reverse_proxy immich:2283 }
    config = {
        "apps": {
            "http": {
                "servers": {
                    "srv0": {
                        "listen": [":443"],
                        "routes": [
                            {
                                "match": [{"host": ["photos.home.example"]}],
                                "handle": [
                                    {
                                        "handler": "subroute",
                                        "routes": [
                                            {
                                                "handle": [
                                                    {
                                                        "handler": "reverse_proxy",
                                                        "upstreams": [{"dial": "immich:2283"}],
                                                    }
                                                ]
                                            }
                                        ],
                                    }
                                ],
                                "terminal": True,
                            },
                            {
                                "match": [{"host": ["*.home.example"]}],
                                "handle": [
                                    {"handler": "reverse_proxy", "upstreams": [{"dial": "x:1"}]}
                                ],
                            },
                        ],
                    }
                }
            }
        }
    }
    domains = _by_host(caddy_domains(config))
    assert set(domains) == {"photos.home.example"}
    photos = domains["photos.home.example"]
    assert photos["proxy"]["upstreams"] == [{"url": "immich:2283", "host": "immich", "port": 2283}]
    assert photos["tls"]["https"] is True


def _domain(host, *urls):
    return CollectedEntity(
        kind="domain",
        external_id=host,
        name=host,
        attributes={"proxy": {"upstreams": [split_upstream(u) for u in urls]}},
    )


def test_upstreams_resolve_to_containers_services_and_guests():
    immich = CollectedEntity(
        kind="container",
        external_id="immich-server",
        name="immich-server",
        attributes={
            "network": {"ports": ["0.0.0.0:2283->2283/tcp"], "ips": ["172.18.0.5"]},
            "compose": {"service": "immich-server"},
        },
    )
    entities = [
        (
            "d",
            CollectedEntity(
                kind="docker_host",
                external_id="docker-01",
                name="docker-01",
                attributes={"address": "10.0.10.21"},
            ),
        ),
        ("d", immich),
        (
            "s",
            CollectedEntity(
                kind="linux_host",
                external_id="adguard",
                name="adguard",
                attributes={"address": "10.0.10.2"},
            ),
        ),
        (
            "s",
            CollectedEntity(
                kind="service",
                external_id="adguard/AdGuardHome.service",
                name="AdGuardHome",
                attributes={"runtime": {"ports": ["0.0.0.0:3000"]}},
            ),
        ),
        (
            "p",
            CollectedEntity(
                kind="vm", external_id="103", name="nas", attributes={"ips": ["10.0.10.50"]}
            ),
        ),
        ("t", _domain("by-ip.example", "http://172.18.0.5:2283")),
        ("t", _domain("by-name.example", "http://immich-server:2283")),
        ("t", _domain("by-port.example", "http://10.0.10.21:2283")),
        ("t", _domain("dns.example", "http://10.0.10.2:3000")),
        ("t", _domain("nas.example", "http://10.0.10.50:5000")),
        ("t", _domain("unknown.example", "http://192.168.99.9:80")),
    ]
    relations = [
        (("d", "container", "immich-server"), ("d", "docker_host", "docker-01"), "runs_on"),
        (
            ("s", "service", "adguard/AdGuardHome.service"),
            ("s", "linux_host", "adguard"),
            "runs_on",
        ),
    ]
    links = {(f[2], t[2]) for f, t, rel in match(entities, relations) if rel == "routes_to"}
    assert links == {
        ("by-ip.example", "immich-server"),
        ("by-name.example", "immich-server"),
        ("by-port.example", "immich-server"),
        ("dns.example", "adguard/AdGuardHome.service"),
        ("nas.example", "103"),
    }
    unknown = next(e for _, e in entities if e.external_id == "unknown.example")
    assert unknown.attributes["proxy"]["upstreams"][0]["matched"] is None
    dns = next(e for _, e in entities if e.external_id == "dns.example")
    assert dns.attributes["proxy"]["upstreams"][0]["matched"] == "AdGuardHome"


def test_upstream_shared_by_two_containers_stays_unmatched():
    a = CollectedEntity(
        kind="container", external_id="a", name="a", attributes={"network": {"ips": ["172.18.0.5"]}}
    )
    b = CollectedEntity(
        kind="container", external_id="b", name="b", attributes={"network": {"ips": ["172.18.0.5"]}}
    )
    d = _domain("x.example", "http://172.18.0.5:80")
    assert [
        link for link in match([("h1", a), ("h2", b), ("t", d)]) if link[2] == "routes_to"
    ] == []
    assert d.attributes["proxy"]["upstreams"][0]["matched"] is None


def test_loopback_only_ports_are_not_reachable_upstreams():
    container = CollectedEntity(
        kind="container",
        external_id="c",
        name="c",
        attributes={
            "network": {
                "ports": ["127.0.0.1:8080->80/tcp", "::1:8081->81/tcp", "0.0.0.0:9000->9000/tcp"]
            }
        },
    )
    service = CollectedEntity(
        kind="service",
        external_id="s",
        name="s",
        attributes={"runtime": {"ports": ["127.0.0.53:53", "[::1]:631", "[::]:22", "*:80"]}},
    )
    assert _published_ports(container) == {("*", 9000)}
    assert _service_ports(service) == {("*", 22), ("*", 80)}


def test_upstream_credentials_are_masked():
    assert split_upstream("http://alice:s3cret@10.0.10.21:8080") == {
        "url": "http://alice:********@10.0.10.21:8080",
        "host": "10.0.10.21",
        "port": 8080,
    }
    assert split_upstream("http://10.0.10.21:8080")["url"] == "http://10.0.10.21:8080"


def test_npm_custom_locations_and_ipv6():
    hosts = [
        {
            "domain_names": ["app.example"],
            "forward_scheme": "http",
            "forward_host": "2001:db8::5",
            "forward_port": 8080,
            "locations": [
                {
                    "path": "/api",
                    "forward_scheme": "http",
                    "forward_host": "api",
                    "forward_port": 9000,
                }
            ],
        }
    ]
    upstreams = _by_host(npm_domains(hosts))["app.example"]["proxy"]["upstreams"]
    assert upstreams == [
        {"url": "http://[2001:db8::5]:8080", "host": "2001:db8::5", "port": 8080},
        {"url": "http://api:9000", "host": "api", "port": 9000},
    ]


def test_caddy_upstreams_stay_with_their_host():
    config = {
        "apps": {
            "http": {
                "servers": {
                    "srv0": {
                        "listen": [":443"],
                        "routes": [
                            {
                                "match": [{"host": ["a.example", "b.example"]}],
                                "handle": [
                                    {
                                        "handler": "subroute",
                                        "routes": [
                                            {
                                                "match": [{"host": ["a.example"]}],
                                                "handle": [
                                                    {
                                                        "handler": "reverse_proxy",
                                                        "upstreams": [{"dial": "a:1"}],
                                                    }
                                                ],
                                            },
                                            {
                                                "match": [{"host": ["b.example"]}],
                                                "handle": [
                                                    {
                                                        "handler": "reverse_proxy",
                                                        "upstreams": [{"dial": "b:2"}],
                                                    }
                                                ],
                                            },
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                }
            }
        }
    }
    domains = _by_host(caddy_domains(config))
    assert [u["url"] for u in domains["a.example"]["proxy"]["upstreams"]] == ["a:1"]
    assert [u["url"] for u in domains["b.example"]["proxy"]["upstreams"]] == ["b:2"]


class _Resp:
    def __init__(self, items, next_page=""):
        self._items, self.headers = items, {"X-Next-Page": next_page}

    def raise_for_status(self):
        pass

    def json(self):
        return self._items


class _Session:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, params, timeout):
        self.calls.append(params["page"])
        return self.pages[params["page"]]


def test_traefik_reads_every_page():
    s = _Session({1: _Resp([1, 2], "2"), 2: _Resp([3], "")})
    assert _get_pages(s, "http://t/api/http/routers") == [1, 2, 3]
    assert s.calls == [1, 2]


def test_udp_and_foreign_bind_addresses_do_not_match():
    def container(name, ports):
        return CollectedEntity(
            kind="container", external_id=name, name=name, attributes={"network": {"ports": ports}}
        )

    host = CollectedEntity(
        kind="docker_host",
        external_id="docker-01",
        name="docker-01",
        attributes={"address": "10.0.10.21"},
    )
    entities = [
        ("d", host),
        ("d", container("dns", ["0.0.0.0:8053->53/udp"])),
        ("d", container("other-ip", ["10.0.10.99:8080->80/tcp"])),
        ("d", container("this-ip", ["10.0.10.21:8081->80/tcp"])),
        ("t", _domain("udp.example", "http://10.0.10.21:8053")),
        ("t", _domain("other.example", "http://10.0.10.21:8080")),
        ("t", _domain("this.example", "http://10.0.10.21:8081")),
    ]
    relations = [
        (("d", "container", n), ("d", "docker_host", "docker-01"), "runs_on")
        for n in ("dns", "other-ip", "this-ip")
    ]
    links = {(f[2], t[2]) for f, t, rel in match(entities, relations) if rel == "routes_to"}
    assert links == {
        ("udp.example", "docker-01"),
        ("other.example", "docker-01"),
        ("this.example", "this-ip"),
    }


def test_caddy_nested_host_cannot_widen_parent():
    def route(hosts, handle):
        return {"match": [{"host": hosts}], "handle": handle}

    proxy = [{"handler": "reverse_proxy", "upstreams": [{"dial": "x:1"}]}]
    config = {
        "apps": {
            "http": {
                "servers": {
                    "srv0": {
                        "listen": [":443"],
                        "routes": [
                            route(
                                ["a.example"],
                                [{"handler": "subroute", "routes": [route(["b.example"], proxy)]}],
                            ),
                            route(
                                ["c.example"],
                                [
                                    {
                                        "handler": "subroute",
                                        "routes": [
                                            route(
                                                ["d.example"],
                                                [
                                                    {
                                                        "handler": "subroute",
                                                        "routes": [route(["e.example"], proxy)],
                                                    }
                                                ],
                                            )
                                        ],
                                    }
                                ],
                            ),
                            route(
                                ["*.home.example"],
                                [
                                    {
                                        "handler": "subroute",
                                        "routes": [route(["app.home.example"], proxy)],
                                    }
                                ],
                            ),
                        ],
                    }
                }
            }
        }
    }
    assert set(_by_host(caddy_domains(config))) == {"app.home.example"}


def test_ambiguous_published_port_does_not_fall_through_to_a_service():
    def entity(kind, name, attributes):
        return CollectedEntity(kind=kind, external_id=name, name=name, attributes=attributes)

    entities = [
        ("d", entity("docker_host", "box", {"address": "10.0.10.30"})),
        ("d", entity("container", "a", {"network": {"ports": ["0.0.0.0:8080->80/tcp"]}})),
        ("d", entity("container", "b", {"network": {"ports": ["10.0.10.30:8080->80/tcp"]}})),
        ("s", entity("linux_host", "box-ssh", {"address": "10.0.10.30"})),
        ("s", entity("service", "web", {"runtime": {"ports": ["0.0.0.0:8080"]}})),
        ("t", _domain("x.example", "http://10.0.10.30:8080")),
    ]
    relations = [
        (("d", "container", "a"), ("d", "docker_host", "box"), "runs_on"),
        (("d", "container", "b"), ("d", "docker_host", "box"), "runs_on"),
        (("s", "service", "web"), ("s", "linux_host", "box-ssh"), "runs_on"),
    ]
    links = {(f[2], t[2]) for f, t, rel in match(entities, relations) if rel == "routes_to"}
    assert links == {("x.example", "box")}
