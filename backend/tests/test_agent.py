"""Compose files of other Docker hosts, read through the agent there (#110).

All values are made up."""

import pytest
import requests
from fastapi.testclient import TestClient

from app.agent import AgentSettings, create_app
from app.collectors.docker import AgentFiles, DockerCollector
from app.config import ConfigError, Settings, SourceConfig
from app.core.scan.sources import hint_for
from app.masking import MASK

TOKEN = "made-up-agent-token-for-the-tests-1234"
COMPOSE = """
services:
  db:
    image: mariadb:10.6
    environment:
      MYSQL_ROOT_PASSWORD: hunter2
"""


@pytest.fixture
def hostfs(tmp_path):
    root = tmp_path / "hostfs"
    (root / "srv" / "wiki").mkdir(parents=True)
    (root / "srv" / "wiki" / "compose.yaml").write_text(COMPOSE)
    return root


@pytest.fixture
def agent(hostfs):
    app = create_app(AgentSettings(token=TOKEN, root=hostfs))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


def _read(agent, path):
    r = agent.get("/api/compose-file", params={"path": path})
    assert r.status_code == 200, r.text
    return r.json()


# --- the agent -------------------------------------------------------------------------------


def test_agent_returns_a_masked_compose_file(agent):
    entry = _read(agent, "/srv/wiki/compose.yaml")
    assert entry["error"] is None and entry["path"] == "/srv/wiki/compose.yaml"
    assert "image: mariadb:10.6" in entry["content"]
    assert f"MYSQL_ROOT_PASSWORD: '{MASK}'" in entry["content"]
    assert "hunter2" not in str(entry)


@pytest.mark.parametrize("header", ["", "Bearer wrong", f"Basic {TOKEN}", TOKEN])
def test_agent_refuses_a_wrong_token(agent, header):
    r = agent.get(
        "/api/compose-file",
        params={"path": "/srv/wiki/compose.yaml"},
        headers={"Authorization": header},
    )
    assert r.status_code == 401
    assert "mariadb" not in r.text


def test_agent_health_needs_no_token_and_says_nothing_else(agent):
    r = agent.get("/api/health", headers={"Authorization": ""})
    assert r.json() == {"status": "ok"}


@pytest.mark.parametrize("token", [None, "", "short"])
def test_agent_does_not_start_without_a_long_token(token, hostfs):
    with pytest.raises(RuntimeError, match="LABDEX_AGENT_TOKEN"):
        create_app(AgentSettings(token=token, root=hostfs))


def test_agent_only_reads(agent):
    for method in ("post", "put", "delete", "patch"):
        assert getattr(agent, method)("/api/compose-file").status_code == 405


def test_agent_does_not_leave_its_folder(agent, hostfs):
    outside = hostfs.parent / "outside.yaml"
    outside.write_text(COMPOSE)
    (hostfs / "srv" / "link.yaml").symlink_to(outside)
    assert _read(agent, "/srv/../../outside.yaml")["error"] == "outside_mount"
    assert _read(agent, "/srv/link.yaml")["error"] == "outside_mount"


def test_agent_only_returns_compose_files(agent, hostfs):
    srv = hostfs / "srv"
    (srv / ".env").write_text("DB_PASSWORD=hunter2\n")
    (srv / "homeassistant.yaml").write_text("mqtt:\n  broker: 10.0.10.4\n")
    (srv / "id_ed25519").write_text("services: {}\n")
    (srv / "extended.yml").write_text("x-env: &env\n  TZ: UTC\nservices: {}\n")
    for name in (".env", "homeassistant.yaml", "id_ed25519"):
        assert _read(agent, f"/srv/{name}") == {
            "path": f"/srv/{name}",
            "content": None,
            "error": "not_compose",
        }
    assert _read(agent, "/srv/extended.yml")["error"] is None


def test_agent_tells_a_missing_folder_from_a_missing_file(agent):
    assert _read(agent, "/srv/wiki/other.yaml")["error"] == "not_found"
    assert _read(agent, "/home/me/app/compose.yaml")["error"] == "agent_not_mounted"


def test_agent_path_map_adds_other_places(hostfs):
    # Docker Desktop reports Windows paths; Portainer keeps its stacks in a volume.
    path_map = {"C:\\Users\\you": str(hostfs / "srv")}
    app = create_app(AgentSettings(token=TOKEN, root=hostfs, path_map=path_map))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        assert _read(client, "C:\\Users\\you\\wiki\\compose.yaml")["error"] is None
        assert _read(client, "/srv/wiki/compose.yaml")["error"] is None
        assert _read(client, "D:\\x\\compose.yaml")["error"] == "agent_not_mounted"


# --- Labdex asking the agent ------------------------------------------------------------------


class FakeResponse:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def _files(monkeypatch, answer):
    calls = []

    def get(self, url, **kwargs):
        calls.append((url, kwargs["params"], self.headers["Authorization"]))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(requests.Session, "get", get)
    return AgentFiles("http://10.0.10.21:8010/", TOKEN), calls


def test_labdex_sends_path_and_token(monkeypatch):
    content = "services:\n  db:\n    image: x\n"
    files, calls = _files(monkeypatch, FakeResponse({"content": content, "error": None}))
    assert files.read("/srv/x.yaml") == {"path": "/srv/x.yaml", "content": content, "error": None}
    assert calls == [
        (
            "http://10.0.10.21:8010/api/compose-file",
            {"path": "/srv/x.yaml"},
            f"Bearer {TOKEN}",
        )
    ]


def test_labdex_masks_what_the_agent_missed(monkeypatch):
    files, _ = _files(monkeypatch, FakeResponse({"content": COMPOSE, "error": None}))
    assert "hunter2" not in str(files.read("/srv/x.yaml"))


def test_labdex_does_not_store_an_answer_that_is_no_compose_file(monkeypatch):
    files, _ = _files(monkeypatch, FakeResponse({"content": "a: [b", "error": None}))
    assert files.read("/srv/x.yaml")["error"] == "invalid_yaml"


@pytest.mark.parametrize(
    ("answer", "message", "hint"),
    [
        (FakeResponse({"detail": "no"}, 401), "agent_token", "auth"),
        (FakeResponse({"detail": "Not Found"}, 404), "agent_url.*404", "not_found"),
        (FakeResponse(ValueError("html")), "agent_url", None),
        (FakeResponse(["a list"]), "agent_url", None),
        (FakeResponse({"content": 5, "error": None}), "agent_url", None),
        (FakeResponse({}), "agent_url", None),
        (FakeResponse({"content": None, "error": None}), "agent_url", None),
        (requests.ConnectionError("Connection refused"), "agent.*Connection refused", "refused"),
        (requests.Timeout("timed out"), "agent.*timed out", "timeout"),
    ],
)
def test_a_broken_agent_is_an_error_of_the_source(monkeypatch, answer, message, hint):
    """Not a missing file: that would look as if every Compose file had been removed."""
    files, _ = _files(monkeypatch, answer)
    with pytest.raises(RuntimeError, match=message) as err:
        files.read("/srv/x.yaml")
    assert TOKEN not in str(err.value)
    assert hint_for(str(err.value)) == hint


def test_docker_source_gets_the_files_from_the_agent(monkeypatch, agent):
    class Containers:
        def list(self, all, ignore_removed=False):
            labels = {
                "com.docker.compose.project": "wiki",
                "com.docker.compose.service": "db",
                "com.docker.compose.project.config_files": "/srv/wiki/compose.yaml",
            }
            attrs = {"Name": "/wiki-db-1", "Config": {"Image": "mariadb:10.6", "Labels": labels}}
            return [type("C", (), {"attrs": attrs})()]

    class Client:
        containers = Containers()

        def info(self):
            return {"Name": "docker-02"}

    monkeypatch.setattr(DockerCollector, "_client", lambda self, source: Client())
    monkeypatch.setattr("app.collectors.docker._image_attrs", lambda client, image_id: None)
    monkeypatch.setattr(
        requests.Session,
        "get",
        lambda self, url, params, **kw: agent.get("/api/compose-file", params=params),
    )
    options = {
        "url": "tcp://10.0.10.21:2375",
        "agent_url": "http://10.0.10.21:8010",
        "agent_token": TOKEN,
    }
    result = DockerCollector().collect(SourceConfig(name="d", type="docker", options=options))
    [project] = [e for e in result.entities if e.kind == "compose_project"]
    [file] = project.attributes["files"]
    assert file["error"] is None and "mariadb:10.6" in file["content"]
    assert "hunter2" not in str(result)


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ("agent_url: http://10.0.10.21:8010", "agent_url needs agent_token"),
        ("agent_token: made-up", "agent_token needs agent_url"),
        ("agent_url: 10.0.10.21:8010\n      agent_token: made-up", "http://"),
        (
            "agent_url: http://a\n      agent_token: made-up\n      path_map: {/srv: /hostfs/srv}",
            "either path_map or agent_url",
        ),
    ],
)
def test_agent_options_are_checked_on_load(tmp_path, options, message):
    path = tmp_path / "config.yaml"
    path.write_text(f"sources:\n  - name: d\n    type: docker\n    options:\n      {options}\n")
    with pytest.raises(ConfigError, match=message) as err:
        Settings(config_file=path, demo=False).load_sources()
    assert "made-up" not in str(err.value)
