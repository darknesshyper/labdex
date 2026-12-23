"""Option models per collector (#133): one declaration for config.yaml, the form and secrets."""

import pytest

from app.collectors import REGISTRY
from app.collectors.options import form_fields, secret_keys
from app.config import ConfigError, Settings
from app.core.config_edit import SCHEMA, is_secret


def _load(tmp_path, options: str, type_: str = "linux") -> Settings:
    path = tmp_path / "config.yaml"
    path.write_text(f"sources:\n  - name: nas\n    type: {type_}\n    options:\n{options}")
    return Settings(config_file=path, demo=False)


def test_every_collector_declares_options():
    for collector in REGISTRY.values():
        assert collector.Options.model_config.get("extra") in ("forbid", "allow")


def test_form_comes_from_the_models():
    assert [f.key for f in SCHEMA["proxmox"]] == [
        "host",
        "user",
        "token_name",
        "token_value",
        "verify_ssl",
    ]
    proxmox = {f.key: f for f in SCHEMA["proxmox"]}
    assert proxmox["user"].required and proxmox["user"].default == "labdex@pve"
    assert proxmox["token_value"].kind == "secret"
    assert proxmox["verify_ssl"].kind == "bool" and proxmox["verify_ssl"].default is True
    docker = {f.key: f for f in SCHEMA["docker"]}
    # The form asks for the URL even though the collector falls back to the local socket.
    assert docker["url"].required and docker["url"].default is None
    assert docker["path_map"].kind == "map"
    # Asks servers on the internet, so nobody gets it without choosing it.
    assert docker["check_updates"].kind == "bool" and docker["check_updates"].default is False
    linux = {f.key: f for f in SCHEMA["linux"]}
    assert linux["port"].kind == "int" and linux["port"].default == 22
    assert linux["key_file"].default == "/data/ssh/id_ed25519"
    assert "known_hosts_file" not in linux  # only config.yaml sets it
    assert "demo" not in SCHEMA


def test_secrets_come_from_the_models():
    assert secret_keys(REGISTRY["nginx_proxy_manager"].Options) == {"password"}
    assert is_secret("proxmox", "token_value")
    assert not is_secret("proxmox", "host")
    assert is_secret("linux", "some_api_key")  # by name, also for hand-written keys


def test_valid_options_load(tmp_path):
    s = _load(tmp_path, "      host: 10.0.10.30\n      user: labdex\n      port: '2222'\n")
    assert s.load_sources()[0].options["port"] == "2222"  # stored as written, parsed on use


def test_missing_option_is_named(tmp_path):
    s = _load(tmp_path, "      user: labdex\n")
    with pytest.raises(ConfigError, match=r"source 1 \(nas\): options.host: Field required"):
        s.load_sources()


def test_typo_is_named(tmp_path):
    s = _load(tmp_path, "      host: 10.0.10.30\n      user: labdex\n      sudo_sss: true\n")
    with pytest.raises(ConfigError, match="options.sudo_sss: not a known option"):
        s.load_sources()


def test_wrong_value_is_named_without_the_value(tmp_path):
    s = _load(tmp_path, "      host: 10.0.10.30\n      user: labdex\n      port: s3cret-ish\n")
    with pytest.raises(ConfigError, match="options.port") as err:
        s.load_sources()
    assert "s3cret-ish" not in str(err.value)


def test_unknown_type_is_named(tmp_path):
    s = _load(tmp_path, "      url: http://x\n", type_="traefk")
    with pytest.raises(ConfigError, match=r"\(nas\): type: unknown, use one of .*traefik"):
        s.load_sources()


def test_secret_from_environment_is_checked_after_expanding(tmp_path, monkeypatch):
    monkeypatch.setenv("NPM_PW", "pw")
    options = "      url: http://npm:81\n      email: a@example.com\n      password: ${NPM_PW}\n"
    s = _load(tmp_path, options, type_="nginx_proxy_manager")
    assert s.load_sources()[0].options["password"] == "pw"


def test_form_fields_keep_declaration_order():
    keys = [f["key"] for f in form_fields(REGISTRY["linux"].Options)]
    assert keys[:3] == ["host", "user", "key_file"]


def test_example_config_loads(tmp_path):
    from pathlib import Path

    example = Path(__file__).parents[2] / "config.example.yaml"
    s = Settings(config_file=example, demo=False)
    assert {src.type for src in s.load_sources()} >= {"proxmox", "docker", "linux", "traefik"}
