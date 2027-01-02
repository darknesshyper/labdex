"""What is reachable from the internet, read from Cloudflare Tunnel (#232)."""

import json

import pytest
import requests

from app.collectors.base import CollectedEntity
from app.collectors.tunnels import CloudflareTunnelCollector, public_hosts
from app.config import SourceConfig
from app.core.analysis.diff import attributes_hash, diff_attributes
from app.core.pipeline import run_pipeline
from app.core.scan.matcher import match
from app.core.scan.sources import hint_for

ACCOUNT = "0123456789abcdef0123456789abcdef"
TOKEN = "made-up-token"
BASE = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/cfd_tunnel"
# As the API lists a tunnel. The connections are where cloudflared dials in from.
TUNNEL = {
    "id": "c1744f8b-0000-4000-8000-000000000001",
    "account_tag": ACCOUNT,
    "name": "homelab",
    "status": "healthy",
    "config_src": "cloudflare",
    "created_at": "2026-01-01T00:00:00Z",
    "metadata": {"note": "private remark"},
    "connections": [{"origin_ip": "203.0.113.7", "colo_name": "fra01"}],
}
CATCH_ALL = {"service": "http_status:404"}


def _rule(hostname, service, **extra):
    return {"hostname": hostname, "service": service, **extra}


def _hosts(*rules, **config):
    return {e.name: e.attributes for e in public_hosts(TUNNEL, {"ingress": [*rules], **config})}


# --- rules of a tunnel --------------------------------------------------------------------------


def test_each_hostname_of_a_tunnel_is_public():
    hosts = _hosts(
        _rule("Photos.home.example", "http://traefik:80"),
        _rule("ssh.home.example", "ssh://10.0.10.21"),
        CATCH_ALL,
    )
    assert hosts == {
        "photos.home.example": {
            "public_via": "cloudflare_tunnel",
            "tunnel": "homelab",
            "tunnel_status": "healthy",
            "login_required": False,
            "targets": [{"url": "http://traefik:80", "host": "traefik", "port": 80}],
        },
        "ssh.home.example": {
            "public_via": "cloudflare_tunnel",
            "tunnel": "homelab",
            "tunnel_status": "healthy",
            "login_required": False,
            "targets": [{"url": "ssh://10.0.10.21", "host": "10.0.10.21", "port": 22}],
        },
    }


def test_several_paths_are_one_hostname():
    hosts = _hosts(
        _rule("home.example", "http://api:8000", path="^/api"),
        _rule("home.example", "http://web:80"),
    )
    assert hosts["home.example"]["targets"] == [
        {"url": "http://api:8000", "host": "api", "port": 8000, "path": "^/api"},
        {"url": "http://web:80", "host": "web", "port": 80, "path": None},
    ]
    # Rows of one table in the UI: the same columns in the same order.
    first, second = hosts["home.example"]["targets"]
    assert list(first) == list(second)


def test_a_name_cloudflared_answers_itself_is_not_public():
    assert _hosts(_rule("old.home.example", "http_status:410"), CATCH_ALL) == {}


def test_a_catch_all_that_leads_somewhere_is_listed_with_its_tunnel():
    assert list(_hosts({"service": "http://traefik:80"})) == ["* (homelab)"]


@pytest.mark.parametrize("service", ["unix:/run/app.sock", "hello_world", "bastion"])
def test_a_service_without_an_address_has_no_host(service):
    target = _hosts(_rule("app.home.example", service))["app.home.example"]["targets"][0]
    assert target == {"url": service, "host": None, "port": None}


LOGIN = {"access": {"required": True, "teamName": "home", "audTag": ["a1"]}}


@pytest.mark.parametrize(
    ("rules", "config", "login"),
    [
        ([{"originRequest": LOGIN}], {}, True),
        ([{}], {"originRequest": LOGIN}, True),
        ([{"originRequest": {"access": {"required": False}}}], {"originRequest": LOGIN}, False),
        ([{"originRequest": LOGIN, "path": "admin"}, {}], {}, False),
        ([{"originRequest": {"noTLSVerify": True}}], {}, False),
    ],
)
def test_login_is_required_only_if_every_rule_asks_for_it(rules, config, login):
    hosts = _hosts(*[_rule("a.example", "http://a:80", **r) for r in rules], **config)
    assert hosts["a.example"]["login_required"] is login


def test_a_host_header_for_the_whole_tunnel_counts_unless_a_rule_has_its_own():
    hosts = _hosts(
        _rule("a.example", "http://traefik:80"),
        _rule("b.example", "http://traefik:80", originRequest={"httpHostHeader": "own.example"}),
        originRequest={"httpHostHeader": "all.example"},
    )
    headers = {name: a["targets"][0]["host_header"] for name, a in hosts.items()}
    assert headers == {"a.example": "all.example", "b.example": "own.example"}


def test_a_wildcard_knows_the_names_that_earlier_rules_take():
    hosts = _hosts(
        _rule("old.home.example", "http_status:410"),
        _rule("health.home.example", "http://checker:80", path="^/health$"),
        _rule("*.home.example", "http://traefik:80"),
        _rule("late.home.example", "http://late:80"),
        _rule("old.home.example", "http://old:80"),
    )
    assert list(hosts) == ["health.home.example", "*.home.example", "late.home.example"]
    assert hosts["*.home.example"]["targets"][0]["excluded"] == ["old.home.example"]
    assert "excluded" not in hosts["late.home.example"]["targets"][0]


def test_credentials_in_a_service_address_are_masked():
    hosts = _hosts(_rule("cam.home.example", "http://admin:s3cret@10.0.10.30:80"))
    assert "s3cret" not in json.dumps(hosts)


def test_a_tunnel_that_goes_down_is_no_change_of_the_homelab():
    up = _hosts(_rule("a.example", "http://a:80"))["a.example"]
    down = {**up, "tunnel_status": "down"}
    assert attributes_hash(up) == attributes_hash(down)
    assert diff_attributes(up, down) == {}


# --- reading the API ----------------------------------------------------------------------------


def _answer(result, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps({"success": status == 200, "result": result}).encode()
    return response


def _collect(monkeypatch, tunnels, configs, status=200):
    """`configs`: tunnel id -> its configuration, or None for 404."""
    calls = []

    def get(self, url, params=None, **kwargs):
        calls.append((url, params))
        assert self.headers["Authorization"] == f"Bearer {TOKEN}"
        if url == BASE:
            start = (params["page"] - 1) * params["per_page"]
            return _answer(tunnels[start : start + params["per_page"]], status)
        config = configs.get(url.removeprefix(f"{BASE}/").removesuffix("/configurations"))
        return _answer(None, 404) if config is None else _answer({"config": config})

    monkeypatch.setattr(requests.Session, "get", get)
    options = {"account_id": ACCOUNT, "api_token": TOKEN}
    source = SourceConfig(name="cf", type="cloudflare_tunnel", options=options)
    return CloudflareTunnelCollector().collect(source).entities, calls


def test_only_the_rules_are_kept_from_the_answers(monkeypatch):
    config = {"ingress": [_rule("a.example", "http://a:80", originRequest=LOGIN), CATCH_ALL]}
    entities, calls = _collect(monkeypatch, [TUNNEL], {TUNNEL["id"]: config})
    assert [e.name for e in entities] == ["a.example"]
    assert calls[0][1]["is_deleted"] == "false"
    stored = json.dumps([vars(e) for e in entities])
    for private in (TOKEN, ACCOUNT, "203.0.113.7", "private remark"):
        assert private not in stored


def test_all_pages_of_tunnels_are_read(monkeypatch):
    tunnels = [{**TUNNEL, "id": f"t{i}", "name": f"t{i}"} for i in range(101)]
    configs = {t["id"]: {"ingress": [_rule(f"{t['id']}.example", "http://a")]} for t in tunnels}
    entities, _ = _collect(monkeypatch, tunnels, configs)
    assert len(entities) == 101


@pytest.mark.parametrize("config", [None, {}, {"ingress": []}])
def test_a_tunnel_with_its_rules_in_a_file_is_not_passed_over(monkeypatch, config):
    local = {**TUNNEL, "config_src": "local"}
    entities, _ = _collect(monkeypatch, [local], {TUNNEL["id"]: config})
    assert [(e.name, e.attributes["rules_unknown"]) for e in entities] == [("* (homelab)", True)]


def test_a_new_tunnel_without_rules_opens_nothing(monkeypatch):
    assert _collect(monkeypatch, [TUNNEL], {})[0] == []


def test_a_refused_token_is_an_error_without_the_token(monkeypatch):
    with pytest.raises(requests.HTTPError) as err:
        _collect(monkeypatch, [TUNNEL], {}, status=403)
    assert hint_for(str(err.value)) == "auth"
    assert TOKEN not in str(err.value)


# --- what a public hostname leads to --------------------------------------------------------------


def _entity(kind, id_, **attributes):
    return ("lab", CollectedEntity(kind, id_, id_, attributes))


def _container(id_, image, ports=(), networks=()):
    return _entity(
        "container",
        id_,
        image={"reference": image},
        network={"ports": list(ports), "networks": list(networks), "ips": []},
    )


def _domain(name, upstream):
    host, port = upstream.split(":")
    proxy = {"type": "traefik", "upstreams": [{"url": upstream, "host": host, "port": int(port)}]}
    return _entity("domain", name, proxy=proxy)


DOCKER = _entity("docker_host", "docker-01", address="10.0.10.21")
HOMELAB = [
    DOCKER,
    _container("traefik", "traefik:v3", ["0.0.0.0:80->80/tcp"]),
    _container("immich", "ghcr.io/immich-app/immich-server:v1"),
    _container("grafana", "grafana/grafana:11", ["127.0.0.1:3000->3000/tcp"]),
    _container("wiki", "requarks/wiki:2"),
    _domain("photos.home.example", "immich:2283"),
    _domain("grafana.home.example", "grafana:3000"),
    _entity("vm", "103", ips=["10.0.10.60"]),
    _domain("nas.home.example", "10.0.10.60:5000"),
    _entity("dns_record", "apps.lan", dns={"answers": ["10.0.10.21"]}),
]


def _links(tunnels):
    """What is exposed, with the rules of each tunnel given by its name."""
    hosts = [
        ("cf", e)
        for name, rules in tunnels.items()
        for e in public_hosts({**TUNNEL, "id": name, "name": name}, {"ingress": rules})
    ]
    links = match([*HOMELAB, *hosts], [])
    return {(f[2], t[2]) for f, t, rel in links if rel == "exposes"}


def _exposed(*rules, homelab=HOMELAB, tunnels=1):
    hosts = [
        ("cf", e)
        for n in range(tunnels)
        for e in public_hosts(
            {**TUNNEL, "id": f"t{n}", "name": f"t{n}"}, {"ingress": list(rules) if n == 0 else []}
        )
    ]
    if tunnels > 1:
        other = {**TUNNEL, "id": "other", "name": "other"}
        hosts += [
            ("cf", e) for e in public_hosts(other, {"ingress": [_rule("o.example", "http://o")]})
        ]
    runs_on = [
        ((s, e.kind, e.external_id), ("lab", "docker_host", "docker-01"), "runs_on")
        for s, e in homelab
        if e.kind in ("container", "service")
    ]
    links = match([*homelab, *hosts], runs_on)
    return {(f[2].split("/")[1], t[2]) for f, t, rel in links if rel == "exposes"}


@pytest.mark.parametrize(
    ("hostname", "service", "expected"),
    [
        # Through the proxy: the proxy and the domain of that name, not the other domains.
        ("photos.home.example", "http://traefik:80", {"traefik", "photos.home.example"}),
        ("photos.home.example", "http://10.0.10.21:80", {"traefik", "photos.home.example"}),
        ("photos.home.example", "http://apps.lan", {"traefik", "photos.home.example"}),
        # The proxy has no such domain.
        ("new.home.example", "http://traefik:80", {"traefik"}),
        # Straight to the service that the domain leads to as well, or to another one.
        ("photos.home.example", "http://immich:2283", {"immich", "photos.home.example"}),
        ("photos.home.example", "http://grafana:3000", {"grafana"}),
        # Every name below the wildcard reaches the proxy.
        (
            "*.home.example",
            "http://traefik:80",
            {"traefik", "photos.home.example", "grafana.home.example", "nas.home.example"},
        ),
        ("a.example", "http://192.0.2.9", set()),
        # Unknown target: what has the same name is probably meant, but a wildcard says nothing.
        ("photos.home.example", "http://192.0.2.9", {"photos.home.example"}),
        ("*.home.example", "http://192.0.2.9", set()),
        # cloudflared answers itself: nothing behind it is reached.
        ("photos.home.example", "hello_world", set()),
        # Straight to the VM behind another domain, and to another port of it.
        ("photos.home.example", "http://10.0.10.60:5000", {"103"}),
        ("photos.home.example", "http://10.0.10.60:443", {"103", "photos.home.example"}),
        # Past the proxy to a service that no domain leads to.
        ("photos.home.example", "http://wiki:80", {"wiki"}),
        ("a.example", "http://localhost:3000", set()),  # no cloudflared in sight
    ],
)
def test_a_public_hostname_is_linked_to_what_it_opens(hostname, service, expected):
    assert {to for _, to in _exposed(_rule(hostname, service))} == expected


def test_the_host_header_decides_which_domain_the_proxy_serves():
    rule = _rule(
        "pics.example",
        "http://traefik:80",
        originRequest={"httpHostHeader": "photos.home.example"},
    )
    assert {to for _, to in _exposed(rule)} == {"traefik", "photos.home.example"}


def test_a_name_with_its_own_rule_does_not_belong_to_the_wildcard():
    exposed = _exposed(
        _rule("photos.home.example", "http://immich:2283"),
        _rule("*.home.example", "http://traefik:80"),
    )
    assert ("*.home.example", "photos.home.example") not in exposed
    assert ("*.home.example", "grafana.home.example") in exposed


def test_a_blocked_name_is_not_reached_through_the_wildcard():
    exposed = _exposed(
        _rule("photos.home.example", "http_status:404"),
        _rule("*.home.example", "http://traefik:80"),
    )
    assert ("*.home.example", "photos.home.example") not in exposed
    assert ("*.home.example", "grafana.home.example") in exposed


def test_each_rule_of_a_wildcard_only_knows_the_names_taken_before_it():
    blocked = _rule("photos.home.example", "http_status:404")
    everything = _rule("*.home.example", "http://traefik:80")
    some = {**everything, "path": "^/share"}
    assert ("*.home.example", "photos.home.example") in _exposed(some, blocked, everything)
    health = _rule("*.home.example", "http://grafana:3000", path="^/health$")
    assert ("*.home.example", "photos.home.example") not in _exposed(health, blocked, everything)


def test_a_name_in_another_tunnel_does_not_belong_to_the_wildcard():
    exposed = _links(
        {
            "a": [_rule("*.home.example", "http://traefik:80")],
            "b": [
                _rule("photos.home.example", "http://immich:2283"),
                _rule("*.example", "http://traefik:80"),  # a wider one takes nothing away
            ],
        }
    )
    assert ("a/*.home.example", "photos.home.example") not in exposed
    assert ("a/*.home.example", "grafana.home.example") in exposed


def test_a_rule_for_one_path_leaves_the_rest_of_the_name_to_the_wildcard():
    exposed = _exposed(
        _rule("photos.home.example", "http://grafana:3000", path="^/health$"),
        _rule("*.home.example", "http://traefik:80"),
    )
    assert ("*.home.example", "photos.home.example") in exposed


def test_a_proxy_from_an_image_of_your_own_is_still_taken_for_the_proxy():
    homelab = [e for e in HOMELAB if e[1].name != "traefik"]
    homelab.append(_container("edge", "registry.home.example/edge:1"))
    exposed = _exposed(_rule("photos.home.example", "http://edge:80"), homelab=homelab)
    assert {to for _, to in exposed} == {"edge", "photos.home.example"}


CLOUDFLARED = _container("cloudflared", "cloudflare/cloudflared:latest", networks=["host"])
LOCALHOST = _rule("a.example", "http://localhost:3000")


def test_localhost_is_the_machine_cloudflared_runs_on():
    # Also finds a port that is only open on that machine.
    assert _exposed(LOCALHOST, homelab=[*HOMELAB, CLOUDFLARED]) == {("a.example", "grafana")}


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("localhost:3000", "grafana"),
        ("127.0.0.1:3000", "grafana"),
        ("127.0.0.2:3000", "second"),
        ("localhost:80", "traefik"),  # open on every address
        ("localhost:4000", "docker-01"),  # only open on the address in the LAN
    ],
)
def test_localhost_only_reaches_what_listens_there(address, expected):
    homelab = [
        *HOMELAB,
        CLOUDFLARED,
        _container("second", "acme/second:1", ["127.0.0.2:3000->3000/tcp"]),
        _container("lan", "acme/lan:1", ["10.0.10.21:4000->4000/tcp"]),
    ]
    rule = _rule("a.example", f"http://{address}")
    assert _exposed(rule, homelab=homelab) == {("a.example", expected)}


def test_localhost_is_no_guess():
    bridge = _container("cloudflared", "cloudflare/cloudflared:latest", networks=["web"])
    assert _exposed(LOCALHOST, homelab=[*HOMELAB, bridge]) == set()
    assert _exposed(LOCALHOST, homelab=[*HOMELAB, CLOUDFLARED], tunnels=2) == set()


# --- on the pages ---------------------------------------------------------------------------------


def _run(session, tmp_path, entities):
    file = tmp_path / "demo.yaml"
    file.write_text(entities)
    run_pipeline(session, [SourceConfig(name="demo", type="demo", options={"file": str(file)})])


PUBLIC = """
entities:
  - {kind: container, id: traefik, attributes: {image: {reference: "traefik:v3"}}}
  - {kind: container, id: immich}
  - {kind: container, id: vault}
  - {kind: domain, id: photos.example, attributes: {proxy: {type: traefik, upstreams: [{host: immich, port: 2283}]}}}
  - {kind: domain, id: vault.example, attributes: {proxy: {type: traefik, upstreams: [{host: vault, port: 80}]}}}
  - kind: public_host
    id: photos.example
    attributes:
      public_via: cloudflare_tunnel
      tunnel: homelab
      tunnel_status: healthy
      login_required: false
      targets:
        - {url: "http://traefik:80", host: traefik, port: 80}
        - {url: "http://192.0.2.9", host: 192.0.2.9, port: 80}
"""


def test_the_service_behind_a_tunnel_is_shown_as_public(client, session, tmp_path):
    _run(session, tmp_path, PUBLIC)
    (host,) = client.get("/api/public").json()
    reached = {r["name"] + "/" + r["kind"]: r["id"] for r in host.pop("reaches")}
    assert set(reached) == {"traefik/container", "photos.example/domain", "immich/container"}
    assert host == {
        "id": host["id"],
        "kind": "public_host",
        "name": "photos.example",
        "via": "cloudflare_tunnel",
        "tunnel": "homelab",
        "status": "healthy",
        "login_required": False,
        "rules_unknown": False,
        "addresses": ["http://traefik:80", "http://192.0.2.9"],
        "unmatched": ["http://192.0.2.9"],
    }
    entity = client.get(f"/api/entities/{reached['immich/container']}").json()
    assert [h["name"] for h in entity["public"]] == ["photos.example"]
    vault = next(e for e in client.get("/api/entities").json() if e["name"] == "vault")
    assert client.get(f"/api/entities/{vault['id']}").json()["public"] == []


def test_without_a_tunnel_nothing_is_listed(client, session, tmp_path):
    _run(session, tmp_path, "entities: [{kind: container, id: wiki}]")
    assert client.get("/api/public").json() == []
