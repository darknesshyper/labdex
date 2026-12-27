"""Which containers have a newer image (issue #75). Nothing here reaches a network."""

import threading
from datetime import timedelta

import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from app import db
from app.collectors.image_registry import RegistryError
from app.config import SourceConfig, settings
from app.core.pipeline import run_pipeline
from app.core.scan import updates
from app.core.scan.run import run_scan
from app.models import Change, ImageCheck, now

ON = [SourceConfig(name="docker", type="docker", options={"check_updates": True})]
OFF = [SourceConfig(name="docker", type="docker")]


class FakeRegistry:
    """Every image has the same tags and digest, or fails with an error."""

    def __init__(self, tags=(), digest="sha256:new", error=None):
        self.answer, self.error, self.asked = {"tags": list(tags), "digest": digest}, error, []

    def __call__(self, host):  # stands in for Registry(host)
        self.asked.append(host)
        return self

    def tags(self, repository):
        return self._reply("tags", repository)

    def digest(self, repository, tag):
        return self._reply("digest", f"{repository}:{tag}")

    def _reply(self, what, about):
        self.asked.append(f"{what} {about}")
        if self.error:
            raise RegistryError(self.error)
        return self.answer[what]


@pytest.fixture
def scan_of(session, tmp_path):
    """Scans a Docker host with these containers: name -> attributes, or just the image."""

    def run(**containers):
        entities = [{"kind": "docker_host", "id": "docker-01"}]
        for name, attributes in containers.items():
            if isinstance(attributes, str):
                attributes = {"image": {"reference": attributes, "digest": f"{name}@sha256:old"}}
            entities.append({"kind": "container", "id": name, "attributes": attributes})
        relations = [{"from": c, "to": "docker-01", "type": "runs_on"} for c in containers]
        path = tmp_path / "homelab.yaml"
        path.write_text(yaml.safe_dump({"entities": entities, "relations": relations}))
        source = SourceConfig(name="docker", type="demo", options={"file": str(path)})
        return run_scan(session, [source])

    return run


def _look_up(session, registry):
    registry.asked.clear()
    updates.look_up(session, {"docker"}, registry)
    return registry.asked


def _shown(session):
    return {c["entity"]["name"]: c for c in updates.image_updates(session, ON)["containers"]}


def _age(session, age):
    for check in session.exec(select(ImageCheck)):
        check.tried_at -= age
        session.add(check)
    session.commit()


# -- what is shown ---------------------------------------------------------------------
def test_newer_versions_and_newer_builds(session, scan_of):
    scan_of(app="ghcr.io/org/app:1.2.0", web="nginx:latest", old="nginx:1.27")
    before = now()
    _look_up(session, FakeRegistry(["1.2.0", "1.3.1", "2.0.0", "latest"]))
    shown = _shown(session)
    app = shown["app"]
    assert (app["image"], app["newer"], app["newer_major"]) == (
        "ghcr.io/org/app:1.2.0",
        "1.3.1",
        "2.0.0",
    )
    assert app["rebuilt"] is True and app["reason"] is None and app["checked_at"] >= before
    assert app["host"]["name"] == "docker-01"
    assert shown["web"]["rebuilt"] is True and shown["web"]["newer"] is None  # no version
    assert shown["old"]["newer"] is None  # 1.27 has no newer tag, only 1.3.1


def test_up_to_date(session, scan_of):
    scan_of(app="ghcr.io/org/app:1.2.0")
    _look_up(session, FakeRegistry(["1.1.0", "1.2.0"], digest="sha256:old"))
    app = _shown(session)["app"]
    assert not (app["newer"] or app["newer_major"] or app["rebuilt"] or app["reason"])


def test_any_digest_of_the_image_counts(session, scan_of):
    """The same build can come from two registries, or its tag was pushed again unchanged."""
    digests = ["app@sha256:first", "app@sha256:second"]
    image = {"reference": "app:latest", "digest": digests[0], "digests": digests}
    scan_of(app={"image": image})
    _look_up(session, FakeRegistry(digest="sha256:second"))
    assert _shown(session)["app"]["rebuilt"] is False


@pytest.mark.parametrize(
    ("attributes", "reason"),
    [
        ({}, "no_tag"),
        ({"image": {"reference": "sha256:4a5c1e8f0d2b"}}, "no_tag"),
        ({"image": {"reference": "app@sha256:old"}}, "no_tag"),  # pinned: there is no newer one
        ({"image": {"reference": "localhost:5000/app:1.0"}}, "local"),
        # Read from Docker, and yet without a digest: never pulled nor pushed.
        ({"image": {"reference": "app:1.0"}, "config": {"env_filtered": True}}, "local"),
        (
            {
                "image": {"reference": "shop-web", "digest": "shop-web@sha256:old"},
                "compose": {"project": "shop", "service": "web"},
            },
            "local",
        ),
        ({"image": {"reference": "app:1.0"}}, "pending"),
    ],
)
def test_images_that_cannot_be_compared(session, scan_of, attributes, reason):
    scan_of(app=attributes)
    app = _shown(session)["app"]
    assert app["reason"] == reason and app["checked_at"] is None
    if reason != "pending":
        assert _look_up(session, FakeRegistry()) == []


def test_answers_that_do_not_help(session, scan_of):
    scan_of(
        gone="app:1.0",
        # Labdex may not read images, so it does not know which `latest` this is.
        unknown={"image": {"reference": "app:latest"}, "config": {"env_filtered": False}},
    )
    _look_up(session, FakeRegistry(["0.9"], digest=None))
    assert _shown(session)["gone"]["reason"] == "tag_gone"
    _age(session, timedelta(days=1))
    _look_up(session, FakeRegistry(["0.9"]))
    unknown = _shown(session)["unknown"]
    assert unknown["reason"] == "no_digest" and unknown["rebuilt"] is False


def test_answer_from_before_an_update_is_not_shown(session, scan_of):
    scan_of(web="nginx:latest")
    _look_up(session, FakeRegistry())
    assert _shown(session)["web"]["rebuilt"] is True
    scan_of(web={"image": {"reference": "nginx:latest", "digest": "nginx@sha256:newest"}})
    web = _shown(session)["web"]
    assert web["reason"] == "pending" and web["rebuilt"] is False


def test_an_image_release_is_no_change_in_the_homelab(session, scan_of):
    scan_of(app="ghcr.io/org/app:1.2.0")
    _look_up(session, FakeRegistry(["1.3.0"]))
    scan = scan_of(app="ghcr.io/org/app:1.2.0")
    assert session.exec(select(Change).where(Change.scan_id == scan.id)).all() == []


# -- asking the registries -------------------------------------------------------------
def test_images_of_one_repository_share_its_tags(session, scan_of):
    scan_of(a="ghcr.io/org/app:1.2", b="ghcr.io/org/app:1.3", c="ghcr.io/org/app:1.2")
    asked = _look_up(session, FakeRegistry(["1.4"]))
    assert asked[0] == "ghcr.io" and asked.count("tags org/app") == 1
    assert _shown(session)["c"]["newer"] == "1.4"


def test_tags_are_only_listed_if_there_is_a_version_to_compare(session, scan_of):
    scan_of(web="nginx:latest")
    asked = _look_up(session, FakeRegistry())
    assert asked == ["docker.io", "digest library/nginx:latest"]


@pytest.mark.parametrize(
    ("error", "again_after"),
    [
        (None, timedelta(hours=20)),
        ("no_access", timedelta(hours=20)),
        ("rate_limited", timedelta(hours=1)),
        ("unreachable", timedelta(hours=1)),
    ],
)
def test_no_registry_is_asked_too_often(session, scan_of, error, again_after):
    scan_of(web="nginx:latest")
    registry = FakeRegistry(error=error)
    assert _look_up(session, registry)
    _age(session, again_after - timedelta(minutes=5))
    assert _look_up(session, registry) == []
    _age(session, timedelta(minutes=5))
    assert _look_up(session, registry)


def test_a_failure_keeps_the_last_answer(session, scan_of):
    scan_of(app="ghcr.io/org/app:1.2.0")
    _look_up(session, FakeRegistry(["1.3.0"]))
    first = _shown(session)["app"]
    _age(session, timedelta(days=1))
    _look_up(session, FakeRegistry(error="unreachable"))
    assert _shown(session)["app"] == {**first, "reason": "unreachable"}


def test_unused_images_are_forgotten(session, scan_of):
    scan_of(web="nginx:latest")
    _look_up(session, FakeRegistry())
    _age(session, timedelta(days=31))
    updates.check_after_scan(session, OFF)
    assert session.exec(select(ImageCheck)).all() == []


def test_a_busy_database_is_tried_again(session, scan_of, monkeypatch):
    scan_of(web="nginx:latest")
    commit, failures = session.commit, [OperationalError("", {}, Exception("locked"))] * 2

    def busy():
        if failures:
            raise failures.pop()
        commit()

    monkeypatch.setattr(session, "commit", busy)
    _look_up(session, FakeRegistry())
    assert _shown(session)["web"]["rebuilt"] is True


# -- when it runs ----------------------------------------------------------------------
def test_nothing_is_asked_unless_switched_on(session, scan_of, monkeypatch):
    scan_of(web="nginx:latest")
    monkeypatch.setattr(updates.threading, "Thread", None)  # starting one would fail loudly
    monkeypatch.setattr(updates, "Registry", None)
    monkeypatch.setattr(updates.log, "exception", pytest.fail)
    disabled = SourceConfig(**{**ON[0].model_dump(), "enabled": False})
    for sources in (OFF, [disabled]):
        updates.check_after_scan(session, sources)
        answer = updates.image_updates(session, sources)
        assert answer["enabled"] is False and answer["containers"] == []


def test_runs_in_the_background_next_to_a_scan(tmp_path, monkeypatch):
    """With a real database file: the scan and the answers are written at the same time."""
    engine = create_engine(f"sqlite:///{tmp_path / 'labdex.db'}")
    db.set_engine(engine)
    db.init_db()
    path = tmp_path / "homelab.yaml"
    names = [f"app{i}" for i in range(20)]
    entities = [
        {"kind": "container", "id": n, "attributes": {"image": {"reference": f"org/{n}:1.0"}}}
        for n in names
    ]
    path.write_text(yaml.safe_dump({"entities": entities}))
    demo = [SourceConfig(name="docker", type="demo", options={"file": str(path)})]
    monkeypatch.setattr(updates, "checked_sources", lambda _sources: {"docker"})
    monkeypatch.setattr(updates, "Registry", FakeRegistry(["1.0", "1.1"]))
    with Session(engine) as session:
        for _ in range(5):
            assert run_pipeline(session, demo).status == "ok"
        for thread in threading.enumerate():
            if thread.name == updates.THREAD:
                thread.join(timeout=30)
        assert not updates.checking()
        checks = session.exec(select(ImageCheck)).all()
    assert len(checks) == 20 and {c.newer for c in checks} == {"1.1"}


def test_a_failure_never_breaks_the_scan(session, monkeypatch, caplog):
    monkeypatch.setattr(settings, "demo", True)
    monkeypatch.setattr(updates, "look_up", lambda *_args: 1 / 0)
    assert run_pipeline(session, [SourceConfig(name="demo", type="demo")]).status == "ok"
    assert "Could not look for newer images" in caplog.text


# -- the API ---------------------------------------------------------------------------
def test_the_demo_answers_without_going_online(client):
    answer = client.get("/api/updates").json()
    assert answer["enabled"] is True and answer["checking"] is False and answer["checked_at"]
    found = {
        c["entity"]["name"]: (c["newer"], c["newer_major"], c["rebuilt"], c["reason"])
        for c in answer["containers"]
    }
    assert found == {
        "immich-postgres": (None, None, False, None),
        "immich-server": ("v1.144.1", "v2.3.1", False, None),
        "traefik": ("v3.6", None, True, None),
        "vaultwarden": ("1.34.3", None, False, None),
    }
    assert {c["host"]["name"] for c in answer["containers"]} == {"docker-01"}


def test_a_container_shows_its_own_update(client):
    listed = {c["entity"]["name"]: c for c in client.get("/api/updates").json()["containers"]}
    traefik = listed["traefik"]
    detail = client.get(f"/api/entities/{traefik['entity']['id']}").json()
    assert detail["update"] == {k: v for k, v in traefik.items() if k not in ("entity", "host")}
    host = client.get(f"/api/entities/{traefik['host']['id']}").json()
    assert host["update"] is None


def test_a_broken_config_is_named(client, monkeypatch, tmp_path):
    traefik = client.get("/api/updates").json()["containers"][0]["entity"]
    config = tmp_path / "config.yaml"
    config.write_text("sources: 5")
    monkeypatch.setattr(settings, "config_file", config)
    monkeypatch.setattr(settings, "demo", False)
    answer = client.get("/api/updates")
    assert answer.status_code == 400 and "config.yaml" in answer.json()["detail"]
    assert client.get(f"/api/entities/{traefik['id']}").json()["update"] is None
