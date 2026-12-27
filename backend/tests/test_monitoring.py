"""Uptime Kuma as a source: which services are monitored (#103). All values are made up."""

import pytest
import requests

from app.collectors.base import CollectedEntity
from app.collectors.monitoring import (
    UptimeKumaCollector,
    host_and_port,
    monitor_entities,
    parse_samples,
)
from app.config import SourceConfig
from app.core.analysis.diff import attributes_hash, diff_attributes
from app.core.analysis.security import security_findings
from app.core.pipeline import run_pipeline
from app.core.scan.matcher import match
from app.core.scan.sources import hint_for
from app.masking import MASK

# As version 2 writes it: with ids and with tags as extra labels. Fields a monitor does not use
# read "null", and "https://" is the empty form field.
METRICS = r"""
# HELP monitor_response_time Monitor Response Time (ms)
# TYPE monitor_response_time gauge
monitor_response_time{monitor_id="1",monitor_name="Photos",monitor_type="http"} 41
# HELP monitor_status Monitor Status (1 = UP, 0= DOWN, 2= PENDING, 3= MAINTENANCE)
# TYPE monitor_status gauge
monitor_status{media="yes",monitor_id="1",monitor_name="Photos",monitor_type="http",monitor_url="https://photos.home.example/api/ping",monitor_hostname="null",monitor_port="null"} 1
monitor_status{monitor_id="2",monitor_name="Router \"main\"",monitor_type="ping",monitor_url="https://",monitor_hostname="10.0.10.1",monitor_port="null"} 0
monitor_status{monitor_id="3",monitor_name="Database",monitor_type="port",monitor_url="https://old.example",monitor_hostname="10.0.10.21",monitor_port="5432"} 3
monitor_status{monitor_id="4",monitor_name="Night backup",monitor_type="push",monitor_url="https://",monitor_hostname="null",monitor_port="null"} 2
monitor_status{monitor_id="5",monitor_name="All of media",monitor_type="group",monitor_url="https://",monitor_hostname="null",monitor_port="null"} 1
"""


def _by_name(text):
    return {e.name: e for e in monitor_entities(parse_samples(text))}


# --- reading the metrics ----------------------------------------------------------------------


def test_monitors_with_their_target_and_status():
    monitors = _by_name(METRICS)
    assert {name: e.attributes for name, e in monitors.items()} == {
        "Photos": {
            "monitor_type": "http",
            "monitored_address": "https://photos.home.example/api/ping",
            "monitor_status": "up",
        },
        'Router "main"': {
            "monitor_type": "ping",
            "monitored_address": "10.0.10.1",
            "monitor_status": "down",
        },
        "Database": {
            "monitor_type": "port",
            "monitored_address": "10.0.10.21:5432",
            "monitor_status": "maintenance",
        },
        "Night backup": {
            "monitor_type": "push",
            "monitored_address": None,
            "monitor_status": "pending",
        },
    }
    assert {e.kind for e in monitors.values()} == {"monitor"}


def test_version_1_has_no_ids():
    text = (
        'monitor_status{monitor_name="Photos",monitor_type="http",'
        'monitor_url="https://photos.home.example",monitor_hostname="null",monitor_port="null"} 1'
    )
    [e] = monitor_entities(parse_samples(text))
    assert (
        e.external_id == "Photos"
        and e.attributes["monitored_address"] == "https://photos.home.example"
    )


@pytest.mark.parametrize(
    "kind, host, port, shown, address",
    [
        ("ping", "fd00::cafe", "null", "fd00::cafe", ("fd00::cafe", None)),
        # Not host "fd00" with port 1234.
        ("ping", "fd00::1234", "null", "fd00::1234", ("fd00::1234", None)),
        ("ping", "[fd00::cafe]", "null", "fd00::cafe", ("fd00::cafe", None)),
        ("port", "fd00::cafe", "5432", "[fd00::cafe]:5432", ("fd00::cafe", 5432)),
        ("port", "[fd00::cafe]", "5432", "[fd00::cafe]:5432", ("fd00::cafe", 5432)),
    ],
)
def test_ipv6_addresses(kind, host, port, shown, address):
    labels = f'monitor_name="x",monitor_type="{kind}",monitor_hostname="{host}"'
    [e] = monitor_entities(parse_samples(f'monitor_status{{{labels},monitor_port="{port}"}} 1'))
    assert e.attributes["monitored_address"] == shown
    assert host_and_port(shown) == address


def test_two_monitors_with_one_name_stay_apart():
    line = 'monitor_status{%smonitor_name="NAS",monitor_type="ping",monitor_hostname="%s"} 1\n'
    with_ids = line % ('monitor_id="7",', "10.0.10.60") + line % ('monitor_id="8",', "10.0.10.61")
    assert {e.external_id for e in monitor_entities(parse_samples(with_ids))} == {
        "NAS (7)",
        "NAS (8)",
    }
    without = line % ("", "10.0.10.60") + line % ("", "10.0.10.61")
    assert {e.external_id for e in monitor_entities(parse_samples(without))} == {
        "NAS (ping 10.0.10.60)",
        "NAS (ping 10.0.10.61)",
    }


def test_monitors_that_only_uptime_kuma_can_tell_apart_are_all_kept():
    """Labdex shows no address for a DNS monitor, so version 1 leaves only the name and type."""
    line = 'monitor_status{monitor_name="DNS",monitor_type="dns",monitor_hostname="%s"} %d\n'
    monitors = monitor_entities(parse_samples(line % ("a.example", 1) + line % ("b.example", 0)))
    assert [(e.external_id, e.attributes["monitor_status"]) for e in monitors] == [
        ("DNS (dns)", "up"),
        ("DNS (dns) 2", "down"),
    ]


def test_credentials_in_an_address_are_masked():
    text = (
        'monitor_status{monitor_name="App",monitor_type="http",'
        'monitor_url="https://me:hunter2@app.home.example/?token=hunter3"} 1'
    )
    [e] = monitor_entities(parse_samples(text))
    assert "hunter" not in str(e) and MASK in e.attributes["monitored_address"]


def test_a_monitor_that_goes_down_is_no_change_of_the_homelab():
    up = {"monitor_type": "http", "monitored_address": "https://a.example", "monitor_status": "up"}
    down = {**up, "monitor_status": "down"}
    assert attributes_hash(up) == attributes_hash(down)
    assert diff_attributes(up, down) == {}


# --- the source -------------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error")


def _collect(monkeypatch, response, **options):
    calls = []

    def get(self, url, **kwargs):
        calls.append((url, self.auth, self.verify))
        return response

    monkeypatch.setattr(requests.Session, "get", get)
    options = {"url": "http://10.0.10.21:3001/", **options}
    source = SourceConfig(name="kuma", type="uptime_kuma", options=options)
    return UptimeKumaCollector().collect(source), calls


def test_the_api_key_is_the_password_without_a_user(monkeypatch):
    result, calls = _collect(monkeypatch, FakeResponse(METRICS), api_key="uk1_made-up")
    assert calls == [("http://10.0.10.21:3001/metrics", ("", "uk1_made-up"), True)]
    assert len(result.entities) == 4


def test_without_a_key_no_login_is_sent(monkeypatch):
    _, calls = _collect(monkeypatch, FakeResponse(METRICS), verify_ssl=False)
    assert calls == [("http://10.0.10.21:3001/metrics", None, False)]


@pytest.mark.parametrize(
    ("response", "message", "hint"),
    [
        (FakeResponse("", 401), "401", "auth"),
        (FakeResponse("<!DOCTYPE html><title>Uptime Kuma</title>"), "No Uptime Kuma", None),
        # Right after a restart there are no readings yet: nothing was removed.
        (FakeResponse("# TYPE monitor_status gauge\n"), "no monitors", None),
        (
            FakeResponse('monitor_status{monitor_name="All",monitor_type="group"} 2\n'),
            "no monitors",
            None,
        ),
    ],
)
def test_an_answer_without_monitors_is_an_error(monkeypatch, response, message, hint):
    with pytest.raises(Exception, match=message) as err:
        _collect(monkeypatch, response)
    assert hint_for(str(err.value)) == hint


# --- what a monitor watches ---------------------------------------------------------------------


def _entity(kind, id_, **attributes):
    return ("lab", CollectedEntity(kind, id_, id_, attributes))


HOMELAB = [
    _entity("vm", "101", ips=["10.0.10.21"]),
    _entity("vm", "102", ips=["10.0.10.60", "fd00::60"]),
    _entity("docker_host", "docker-01", address="10.0.10.21"),
    _entity(
        "container",
        "postgres",
        network={"ports": ["0.0.0.0:5432->5432/tcp"], "networks": [], "ips": []},
    ),
    _entity("node", "pve1", node_network={"interfaces": [{"addresses": ["10.0.10.5/24"]}]}),
    _entity("domain", "photos.home.example", proxy={"upstreams": []}),
    _entity("dns_record", "nas.lan", dns={"answers": ["10.0.10.60"]}),
    _entity("dns_record", "both.lan", dns={"answers": ["10.0.10.60", "10.0.10.21"]}),
]
RUNS_ON = [(("lab", "container", "postgres"), ("lab", "docker_host", "docker-01"), "runs_on")]


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("https://photos.home.example/api/ping", "photos.home.example"),
        ("https://PHOTOS.home.example", "photos.home.example"),
        ("10.0.10.21:5432", "postgres"),
        ("http://10.0.10.21:9999", "docker-01"),
        ("10.0.10.60", "102"),
        ("fd00::60", "102"),
        ("http://nas.lan:5000", "102"),
        ("https://10.0.10.5:8006", "pve1"),
        ("pve1", "pve1"),
        ("both.lan", None),  # two machines answer: no guess
        ("https://www.example.com", None),
        ("http://[broken", None),
        (None, None),
    ],
)
def test_a_monitor_is_linked_to_what_it_watches(target, expected):
    monitor = _entity("monitor", "m", monitor_type="http", monitored_address=target)
    links = [link for link in match([*HOMELAB, monitor], RUNS_ON) if link[2] == "monitors"]
    assert [to[2] for _, to, _ in links] == ([expected] if expected else [])


def test_a_dns_monitor_watches_the_name_not_the_service():
    monitor = _entity("monitor", "m", monitor_type="dns", monitored_address=None)
    assert [r for r in match([*HOMELAB, monitor], RUNS_ON) if r[2] == "monitors"] == []
    text = 'monitor_status{monitor_name="DNS",monitor_type="dns",monitor_hostname="a.example"} 1'
    assert monitor_entities(parse_samples(text))[0].attributes["monitored_address"] is None


# --- on the pages ---------------------------------------------------------------------------------


def _demo(tmp_path, monitors, name="demo", extra=""):
    file = tmp_path / f"{name}.yaml"
    file.write_text(
        """
entities:
  - {kind: container, id: wiki}
  - {kind: domain, id: photos.home.example, attributes: {proxy: {upstreams: []}}}
  - {kind: domain, id: wiki.home.example, attributes: {proxy: {upstreams: [{host: wiki, port: 80}]}}}
  - {kind: domain, id: off.home.example, attributes: {proxy: {active: false, upstreams: []}}}
  - {kind: domain, id: "*.home.example", attributes: {proxy: {upstreams: []}}}
  - {kind: domain, id: new.home.example, attributes: {proxy: {upstreams: []}}}
"""
        + monitors
    )
    return SourceConfig(name=name, type="demo", options={"file": str(file)})


MONITORS = """
  - {kind: monitor, id: Photos, attributes: {monitor_type: http, monitored_address: "https://photos.home.example", monitor_status: down}}
  - {kind: monitor, id: Wiki, attributes: {monitor_type: port, monitored_address: "wiki:80", monitor_status: up}}
"""


def _unmonitored(session):
    return [f["entity"]["name"] for f in security_findings(session) if f["kind"] == "not_monitored"]


def test_domains_without_a_monitor_get_a_hint(session, tmp_path):
    run_pipeline(session, [_demo(tmp_path, MONITORS)])
    # wiki: its container is watched; off: switched off; "*": no address one could watch.
    assert _unmonitored(session) == ["new.home.example"]


def test_no_hint_without_uptime_kuma(session, tmp_path):
    run_pipeline(session, [_demo(tmp_path, "")])
    assert _unmonitored(session) == []


def test_no_hint_while_a_second_uptime_kuma_cannot_be_read(session, tmp_path):
    first = _demo(tmp_path, MONITORS)
    second = SourceConfig(name="k2", type="demo", options={"file": str(tmp_path / "k2.yaml")})
    (tmp_path / "k2.yaml").write_text(
        'entities: [{kind: monitor, id: New, attributes: {monitored_address: "https://new.home.example"}}]'
    )
    run_pipeline(session, [first, second])
    assert _unmonitored(session) == []
    (tmp_path / "k2.yaml").unlink()
    run_pipeline(session, [first, second])
    assert _unmonitored(session) == []


def test_the_domain_page_names_the_monitor_and_its_status(client, session, tmp_path):
    run_pipeline(session, [_demo(tmp_path, MONITORS)])
    entities = {e["name"]: e["id"] for e in client.get("/api/entities").json()}
    detail = client.get(f"/api/entities/{entities['photos.home.example']}").json()
    [monitor] = [r for r in detail["related"] if r["type"] == "monitors"]
    assert monitor["direction"] == "in" and monitor["entity"]["name"] == "Photos"
    assert monitor["status"] == "down"
    detail = client.get(f"/api/entities/{entities['Wiki']}").json()
    assert [(r["direction"], r["status"]) for r in detail["related"]] == [("out", None)]
