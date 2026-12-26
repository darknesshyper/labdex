"""Notifications after a scan (issue #62). Nothing here reaches a network."""

import copy
from types import SimpleNamespace

import pytest
import requests
import yaml

from app.collectors.demo import DEFAULT_FILE
from app.config import ConfigError, NotifyConfig, NotifyTarget, Settings, SourceConfig, settings
from app.core.output import notify
from app.core.scan.run import run_scan
from app.models import Change, Entity

DEMO = yaml.safe_load(DEFAULT_FILE.read_text())


@pytest.fixture
def scan_of(session, tmp_path):
    def run(edit=None):
        data = copy.deepcopy(DEMO)
        if edit:
            edit({e["id"]: e for e in data["entities"]}, data)
        path = tmp_path / "homelab.yaml"
        path.write_text(yaml.safe_dump(data))
        options = {"file": str(path)}
        return run_scan(session, [SourceConfig(name="demo", type="demo", options=options)])

    return run


@pytest.fixture
def posts(monkeypatch):
    """What would have been sent; the answer can be replaced."""

    class Posts(list):
        status = 200
        error = None

    sent = Posts()

    def post(**kwargs):
        sent.append(kwargs)
        if sent.error:
            raise sent.error
        response = requests.Response()
        response.status_code = sent.status
        if sent.status == 302:
            response.headers["Location"] = "http://elsewhere.example"
        return response

    monkeypatch.setattr(notify.requests, "post", lambda **kw: post(**kw))
    return sent


def _target(type="webhook", **options):
    return NotifyTarget(type=type, url="https://hooks.example/abc", **options)


def _upgrade(by_id, _data):
    by_id["traefik"]["attributes"]["image"]["reference"] = "traefik:v9.9"


def _privileged(by_id, _data):
    by_id["traefik"]["attributes"].setdefault("runtime", {})["privileged"] = True


def _report(**extra):
    changes = [
        {
            "kind": "modified",
            "entity": {"id": 7, "kind": "container", "name": "app", "url": None},
            "fields": ["image.reference"],
        }
    ]
    return {
        "scan_id": 2,
        "status": "ok",
        "url": "https://labdex.example/changes/?scan=2",
        "changes": changes,
        "findings": [],
        **extra,
    }


def test_first_and_unchanged_scans_send_nothing(session, scan_of):
    assert notify.build_report(session, scan_of(), None) is None
    report = notify.build_report(session, scan_of(), None)
    assert report["changes"] == [] and report["findings"] == []
    assert notify.for_target(report, _target()) is None


def test_report_names_fields_but_no_values(session, scan_of):
    scan_of()
    report = notify.build_report(session, scan_of(_upgrade), "https://labdex.example/")
    [change] = report["changes"]
    assert change["fields"] == ["image.reference"]
    assert change["entity"]["url"].startswith("https://labdex.example/entity/?id=")
    assert "v9.9" not in str(report)
    assert notify.title(report) == "Labdex: 1 modified"
    assert notify.body(report) == "~ container traefik (image.reference)"


def test_items_of_a_list_are_not_named(session, scan_of):
    scan_of()
    scan = scan_of()
    entity = Entity(source="demo", kind="domain", external_id="x", name="app.example.org")
    session.add(entity)
    session.flush()
    diff = {
        "proxy.upstreams[http://[fd00::5]:8080]": {"old": {}, "new": None},
        "proxy.upstreams[http://new.example:8080].host": {"old": "a", "new": "b"},
        "tls.provider": {"old": "a", "new": "b"},
    }
    session.add(Change(scan_id=scan.id, entity_id=entity.id, kind="modified", diff=diff))
    session.commit()
    [change] = notify.build_report(session, scan, None)["changes"]
    assert change["fields"] == ["proxy.upstreams", "tls.provider"]


def test_only_new_security_hints_are_reported(session, scan_of):
    scan_of()
    first = notify.build_report(session, scan_of(_privileged), None)
    assert [(f["kind"], f["entity"]["name"]) for f in first["findings"]] == [
        ("privileged", "traefik")
    ]
    # The text says it all; the raw parameters are not part of the message.
    assert set(first["findings"][0]) == {"severity", "kind", "text", "entity"}
    assert notify.build_report(session, scan_of(_privileged), None)["findings"] == []


def test_targets_filter_by_event_kind_and_severity(session, scan_of):
    scan_of()
    report = notify.build_report(session, scan_of(_privileged), None)
    only = notify.for_target(report, _target(events=["security"], min_severity="high"))
    assert only["changes"] == [] and len(only["findings"]) == 1
    assert notify.for_target(report, _target(events=["changes"]))["findings"] == []
    assert notify.for_target(report, _target(kinds=["vm"])) is None


def test_removed_entries_and_long_lists(session, scan_of):
    scan_of()

    def remove(_by_id, data):
        data["entities"] = [e for e in data["entities"] if e["id"] != "vaultwarden"]
        data["relations"] = [
            r for r in data["relations"] if "vaultwarden" not in (r["from"], r["to"])
        ]

    report = notify.build_report(session, scan_of(remove), None)
    assert "- container vaultwarden" in notify.body(report)

    many = _report(changes=_report()["changes"] * 100)
    assert len(notify.body(many).splitlines()) == notify.MAX_LINES + 1
    assert notify.body(many).endswith("… and 80 more")
    assert len(notify.body(many, limit=300, link=True).encode()) <= 300


def test_ntfy_and_gotify_requests():
    r = notify.request_for(_target("ntfy", token="tk_made_up"), _report())
    assert r["url"] == "https://hooks.example/abc"
    assert r["headers"]["Authorization"] == "Bearer tk_made_up"
    assert r["headers"]["Click"] == "https://labdex.example/changes/?scan=2"
    assert r["data"] == b"~ container app (image.reference)"

    r = notify.request_for(_target("gotify", token="made-up"), _report())
    assert r["url"] == "https://hooks.example/abc/message"
    assert r["headers"] == {"X-Gotify-Key": "made-up"}
    assert r["json"]["extras"]["client::notification"]["click"]["url"].endswith("scan=2")


def test_chat_messages_cannot_mention_anyone():
    changes = _report()["changes"]
    changes[0]["entity"]["name"] = "<!channel> @everyone"
    r = notify.request_for(_target("discord"), _report(changes=changes))
    assert r["json"]["allowed_mentions"] == {"parse": []}
    r = notify.request_for(_target("slack"), _report(changes=changes))
    assert "<" not in r["json"]["text"] and "&lt;!channel&gt;" in r["json"]["text"]


def test_errors_never_contain_the_address(posts):
    posts.error = requests.ConnectionError("Max retries exceeded with url: /abc")
    assert notify.send(_target(), _report()) == "Connection failed"
    posts.error = None
    posts.status = 404
    assert notify.send(_target(), _report()) == "HTTP 404"
    posts.status = 304
    assert notify.send(_target(), _report()) == "HTTP 304"
    posts.status = 302
    assert "redirected" in notify.send(_target(), _report())
    assert posts[-1]["allow_redirects"] is False


def test_a_broken_target_does_not_stop_the_scan(session, scan_of, posts, monkeypatch, caplog):
    class Now:
        def __init__(self, target, args, daemon):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    monkeypatch.setattr(notify, "threading", SimpleNamespace(Thread=Now))
    scan_of()
    scan = scan_of(_upgrade)
    posts.status = 500
    config = NotifyConfig(targets=[_target(name="hook"), _target(kinds=["vm"])])
    notify.notify_after_scan(session, scan, lambda: config)
    assert len(posts) == 1 and posts[0]["json"]["changes"]
    assert "Notification to hook failed: HTTP 500" in caplog.text

    def broken():
        raise ConfigError("config.yaml: notify: broken")

    notify.notify_after_scan(session, scan, broken)
    assert len(posts) == 1


def test_credentials_in_names_are_masked(session, scan_of):
    scan_of()
    scan = scan_of()
    entity = Entity(source="demo", kind="domain", external_id="x", name="http://u:made-up@h")
    session.add(entity)
    session.flush()
    session.add(Change(scan_id=scan.id, entity_id=entity.id, kind="added"))
    session.commit()
    assert "made-up" not in str(notify.build_report(session, scan, None))


def _load(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return Settings(config_file=path, demo=False).load_notify()


def test_config_is_read_with_secrets_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("LABDEX_SECRET_HOOK", "https://discord.example/made-up")
    text = "notify:\n  targets:\n    - {type: discord, url: '${LABDEX_SECRET_HOOK}'}\n"
    assert _load(tmp_path, text).targets[0].url == "https://discord.example/made-up"
    assert _load(tmp_path, "sources: []\n") is None


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("{type: pager, url: 'http://x'}", "targets.0.type"),
        ("{type: ntfy, url: made-up-value}", "targets.0.url"),
        ("{type: ntfy, url: 'https://'}", "targets.0.url"),
        ("{type: ntfy, url: 'http://x:made-up-value'}", "targets.0.url"),
        ("{type: ntfy, url: 'http://x', topic: a}", "targets.0.topic"),
        ("{type: gotify, url: 'http://x'}", "gotify needs the token"),
        ("{type: ntfy, url: 'http://x', kinds: [vms]}", "targets.0.kinds.0"),
        ("{type: ntfy, url: '${LABDEX_PASSWORD}'}", "LABDEX_* variables cannot be used"),
        ("just text", "targets.0"),
    ],
)
def test_config_errors_say_where_but_not_what(tmp_path, target, message):
    with pytest.raises(ConfigError) as exc:
        _load(tmp_path, f"notify:\n  targets:\n    - {target}\n")
    assert message in str(exc.value) and "made-up-value" not in str(exc.value)


@pytest.mark.parametrize("section", ["[]", "{targets: {}}", "text", "{targets: ntfy}"])
def test_a_section_of_the_wrong_form_is_an_error(tmp_path, section):
    with pytest.raises(ConfigError, match="notify: expected 'targets:'"):
        _load(tmp_path, f"notify: {section}\n")


def test_api_lists_and_tests_targets_without_addresses(client, tmp_path, monkeypatch, posts):
    assert client.get("/api/notifications").json() == []
    path = tmp_path / "config.yaml"
    path.write_text(
        "notify:\n  targets:\n    - {type: slack, name: chat, url: 'https://hooks.example/abc'}\n"
    )
    monkeypatch.setattr(settings, "demo", False)
    monkeypatch.setattr(settings, "config_file", path)
    r = client.get("/api/notifications")
    assert r.json() == [{"name": "chat", "type": "slack", "events": ["changes", "security"]}]
    assert client.post("/api/notifications/test").json() == [{**r.json()[0], "error": None}]
    assert "test message" in posts[0]["json"]["text"]
    path.write_text("notify:\n  targets: 5\n")
    assert client.get("/api/notifications").status_code == 400
