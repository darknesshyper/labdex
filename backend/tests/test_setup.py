"""#74: a missing or broken config.yaml is explained, never a crash."""

import pytest

from app.config import ConfigError, Settings


def _settings(tmp_path, text=None):
    path = tmp_path / "config.yaml"
    if text is not None:
        path.write_text(text)
    return Settings(config_file=path, demo=False)


def test_missing(tmp_path):
    status = _settings(tmp_path).config_status()
    assert status["state"] == "missing" and not status["editable"]


def test_empty_and_ok(tmp_path):
    assert _settings(tmp_path, "").config_status()["state"] == "empty"
    assert _settings(tmp_path, "sources: []\n").config_status()["state"] == "empty"
    ok = _settings(tmp_path, "sources:\n  - name: a\n    type: demo\n").config_status()
    assert ok["state"] == "ok" and ok["sources"] == 1


def test_yaml_error_names_the_line(tmp_path):
    status = _settings(tmp_path, "sources:\n  - name: a\n   type: demo\n").config_status()
    assert status["state"] == "invalid"
    assert "line 3" in status["error"]


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("- a\n", "top level"),
        ("sources:\n  name: a\n", "must be a list"),
        ("sources:\n  - just-a-string\n", "source 1 must be a mapping"),
        ("sources:\n  - name: a\n", "source 1: type"),
        ("sources:\n  - {name: a, type: demo}\n  - {name: a, type: demo}\n", "unique: a"),
    ],
)
def test_structure_errors(tmp_path, text, part):
    with pytest.raises(ConfigError) as err:
        _settings(tmp_path, text).load_sources()
    assert part in str(err.value)


def test_error_never_contains_values(tmp_path):
    text = "sources:\n  - name: a\n    type: demo\n    enabled: hunter2\n"
    status = _settings(tmp_path, text).config_status()
    assert status["state"] == "invalid" and "hunter2" not in status["error"]


def test_api(client, tmp_path, monkeypatch):
    from app.config import settings

    assert client.get("/api/setup").json()["state"] == "demo"
    monkeypatch.setattr(settings, "demo", False)
    monkeypatch.setattr(settings, "config_file", tmp_path / "config.yaml")
    assert client.get("/api/setup").json()["state"] == "missing"
    (tmp_path / "config.yaml").write_text("sources: {}\n  bad")
    r = client.post("/api/scans", headers={"X-Labdex-CSRF": "1"})
    assert r.status_code == 400 and "config.yaml" in r.json()["detail"]


def test_unreadable_and_odd_configs_are_config_errors(tmp_path):
    from app.config import ConfigError, Settings

    folder = tmp_path / "dir.yaml"
    folder.mkdir()
    binary = tmp_path / "bin.yaml"
    binary.write_bytes(b"\xff\xfe\x00sources")
    intkey = tmp_path / "int.yaml"
    intkey.write_text("sources:\n  - 1: x\n    name: a\n    type: demo\n")
    falsy = tmp_path / "falsy.yaml"
    falsy.write_text("sources: {}\n")
    for path in (folder, binary, intkey, falsy):
        s = Settings(config_file=path)
        assert s.config_status()["state"] == "invalid", path
        try:
            s.load_sources()
        except ConfigError:
            pass
        else:
            raise AssertionError(path)


def test_sources_api_explains_a_broken_config(client, tmp_path, monkeypatch):
    from app.config import settings

    path = tmp_path / "config.yaml"
    path.write_text("sources:\n  name: a\n")
    monkeypatch.setattr(settings, "demo", False)
    monkeypatch.setattr(settings, "config_file", path)
    res = client.get("/api/sources")
    assert res.status_code == 400 and "must be a list" in res.json()["detail"]
    res = client.post("/api/sources/a/test", headers={"X-Labdex-CSRF": "1"})
    assert res.status_code == 400
