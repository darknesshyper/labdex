"""Editing config.yaml from the web UI (issue #119)."""

import pytest

from app.config import settings

ORIGINAL = """\
# My homelab
sources:
  - name: pve
    type: proxmox
    options:
      host: 10.0.10.5   # the cluster
      user: labdex@pve
      token_name: labdex
      token_value: "s3cr3t-token"
      verify_ssl: false
  - name: npm
    type: nginx_proxy_manager
    options:
      url: http://10.0.10.21:81
      email: labdex@example.com
      password: "${NPM_PASSWORD}"

# Height of my rack
rack:
  height: 12
"""


@pytest.fixture
def cfg(client, tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(ORIGINAL)
    monkeypatch.setattr(settings, "demo", False)
    monkeypatch.setattr(settings, "config_file", path)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "config_edit", True)
    monkeypatch.setenv("NPM_PASSWORD", "from-env")
    return path


def _get(client):
    r = client.get("/api/config")
    assert r.status_code == 200
    return r.json()


def test_view_never_returns_secrets(client, cfg):
    data = _get(client)
    assert "s3cr3t" not in str(data) and "from-env" not in str(data)
    pve = data["sources"][0]
    assert pve["options"]["host"] == "10.0.10.5"
    assert pve["secrets"] == {"token_value": {"set": True, "env": None}}
    assert data["sources"][1]["secrets"]["password"] == {"set": True, "env": "${NPM_PASSWORD}"}
    assert data["editable"] is True and data["rack"] == {"height": 12}


def test_edit_keeps_comments_and_untouched_secret(client, cfg):
    data = _get(client)
    body = {
        "version": data["version"],
        "name": "pve",
        "type": "proxmox",
        "options": {**data["sources"][0]["options"], "user": "docs@pve"},
    }
    r = client.put("/api/config/sources/pve", json=body)
    assert r.status_code == 200, r.text
    text = cfg.read_text()
    assert "# My homelab" in text and "# Height of my rack" in text and "# the cluster" in text
    assert "user: docs@pve" in text
    assert 'token_value: "s3cr3t-token"' in text
    assert (cfg.parent / "config.yaml.bak").read_text() == ORIGINAL
    assert settings.load_sources()[0].options["token_value"] == "s3cr3t-token"


def test_changed_host_or_url_needs_the_secret_again(client, cfg):
    data = _get(client)
    moved = {
        "version": data["version"],
        "name": "pve",
        "type": "proxmox",
        "options": {**data["sources"][0]["options"], "host": "203.0.113.9"},
    }
    for path in ("/api/config/sources/pve", "/api/config/test"):
        payload = {**moved, "original": "pve"} if path.endswith("test") else moved
        r = (client.post if path.endswith("test") else client.put)(path, json=payload)
        assert r.status_code == 422
        assert "token_value: enter it again or remove it, host changed" in r.json()["detail"]
    assert "203.0.113.9" not in cfg.read_text()

    npm = data["sources"][1]
    body = {"version": data["version"], **{k: npm[k] for k in ("name", "type")}}
    body["options"] = {**npm["options"], "url": "http://203.0.113.9:81"}
    assert client.put("/api/config/sources/npm", json=body).status_code == 422

    r = client.put(
        "/api/config/sources/pve", json={**moved, "secrets": {"token_value": "typed-again"}}
    )
    assert r.status_code == 200, r.text
    assert settings.load_sources()[0].options["token_value"] == "typed-again"


def test_changed_agent_url_needs_the_agent_token_again(client, cfg):
    body = {
        "version": _get(client)["version"],
        "name": "docker-02",
        "type": "docker",
        "options": {"url": "tcp://10.0.10.22:2375", "agent_url": "http://10.0.10.22:8010"},
        "secrets": {"agent_token": "made-up"},
    }
    r = client.put("/api/config/sources/_new", json=body)
    assert r.status_code == 200, r.text
    body = {**body, "version": r.json()["version"], "secrets": {}}
    body["options"] = {**body["options"], "agent_url": "http://203.0.113.9:8010"}
    r = client.put("/api/config/sources/docker-02", json=body)
    assert r.status_code == 422
    assert "agent_token: enter it again or remove it, agent_url changed" in r.json()["detail"]


def test_add_rename_delete_and_secret_change(client, cfg):
    v = _get(client)["version"]
    new = {
        "version": v,
        "name": "docker-01",
        "type": "docker",
        "options": {"url": "tcp://10.0.10.21:2375", "path_map": {"/srv": "/hostfs/srv"}},
    }
    r = client.put("/api/config/sources/_new", json=new)
    assert r.status_code == 200, r.text
    v = r.json()["version"]
    assert [s.name for s in settings.load_sources()] == ["pve", "npm", "docker-01"]
    assert settings.load_sources()[2].options["path_map"] == {"/srv": "/hostfs/srv"}

    r = client.put(
        "/api/config/sources/pve",
        json={
            "version": v,
            "name": "pve-cluster",
            "type": "proxmox",
            "options": {"host": "h", "user": "u@pve", "token_name": "t"},
            "secrets": {"token_value": "new-token"},
        },
    )
    assert r.status_code == 200, r.text
    v = r.json()["version"]
    pve = settings.load_sources()[0]
    assert pve.name == "pve-cluster" and pve.options["token_value"] == "new-token"
    assert "verify_ssl" not in pve.options  # left out of the form: removed

    r = client.delete(f"/api/config/sources/npm?version={v}")
    assert r.status_code == 200
    assert [s.name for s in settings.load_sources()] == ["pve-cluster", "docker-01"]


def test_conflict_when_file_changed_on_disk(client, cfg):
    v = _get(client)["version"]
    cfg.write_text(ORIGINAL + "\n# edited by hand\n")
    r = client.delete(f"/api/config/sources/npm?version={v}")
    assert r.status_code == 409
    assert "edited by hand" in cfg.read_text()


def test_invalid_input_is_refused_without_writing(client, cfg):
    v = _get(client)["version"]
    for body in (
        {"name": "pve", "type": "docker", "options": {"url": "x"}},  # duplicate name
        {"name": "bad name!", "type": "docker", "options": {"url": "x"}},
        {"name": "x", "type": "nope", "options": {}},
        {"name": "x", "type": "proxmox", "options": {"host": "h"}},  # required missing
        {"name": "x", "type": "linux", "options": {"host": "h", "user": "u", "port": "abc"}},
    ):
        r = client.put("/api/config/sources/_new", json={"version": v, **body})
        assert r.status_code == 422, body
    assert cfg.read_text() == ORIGINAL


def test_read_only_without_login_or_opt_in(client, cfg, monkeypatch):
    monkeypatch.setattr(settings, "config_edit", False)
    assert _get(client)["editable"] is False
    v = _get(client)["version"]
    assert client.delete(f"/api/config/sources/npm?version={v}").status_code == 403
    assert client.post("/api/config/ssh-key").status_code == 403


def test_rack_and_export_sections(client, cfg):
    v = _get(client)["version"]
    r = client.put("/api/config/rack", json={"version": v, "value": {"height": 0}})
    assert r.status_code == 422
    r = client.put("/api/config/rack", json={"version": v, "value": {"height": 18}})
    assert r.status_code == 200
    assert settings.load_rack().height == 18 and "# Height of my rack" in cfg.read_text()
    v = r.json()["version"]
    docs = str(cfg.parent / "docs")
    value = {"dir": docs, "git": {"commit": True, "push": False, "message": "m"}}
    r = client.put("/api/config/export", json={"version": v, "value": value})
    assert r.status_code == 200
    assert str(settings.load_export().dir) == docs
    r = client.put("/api/config/export", json={"version": r.json()["version"], "value": None})
    assert settings.load_export() is None


def test_creates_missing_file(client, cfg):
    cfg.unlink()
    data = _get(client)
    assert data["exists"] is False
    body = {"version": data["version"], "name": "d", "type": "docker", "options": {"url": "u"}}
    assert client.put("/api/config/sources/_new", json=body).status_code == 200
    assert cfg.stat().st_mode & 0o777 == 0o600
    assert settings.load_sources()[0].name == "d"


def test_ssh_key_public_half_only(client, cfg):
    assert client.get("/api/config/ssh-key").json()["exists"] is False
    key = client.post("/api/config/ssh-key").json()
    assert key["public_key"].startswith("ssh-ed25519 ")
    assert "PRIVATE" not in str(key)
    private = cfg.parent / "ssh" / "id_ed25519"
    assert private.stat().st_mode & 0o777 == 0o600
    assert client.post("/api/config/ssh-key").json()["public_key"] == key["public_key"]


def test_env_reference_missing_is_a_config_error(cfg, monkeypatch):
    monkeypatch.delenv("NPM_PASSWORD")
    from app.config import ConfigError

    with pytest.raises(ConfigError, match="NPM_PASSWORD"):
        settings.load_sources()


def test_new_source_goes_above_trailing_comments(client, cfg):
    cfg.write_text(
        ORIGINAL.replace("\n# Height", "  # - name: caddy\n  #   type: caddy\n\n# Height")
    )
    v = _get(client)["version"]
    body = {"version": v, "name": "d", "type": "docker", "options": {"url": "u"}}
    assert client.put("/api/config/sources/_new", json=body).status_code == 200
    text = cfg.read_text()
    assert text.index("- name: d") < text.index("# - name: caddy") < text.index("# Height")
    v = _get(client)["version"]
    for name in ("d", "npm", "pve"):
        r = client.delete(f"/api/config/sources/{name}?version={v}")
        assert r.status_code == 200, r.text
        v = r.json()["version"]
    text = cfg.read_text()
    assert "# - name: caddy" in text and "# Height of my rack" in text
    assert settings.load_sources() == [] and settings.load_rack().height == 12


def test_env_refs_only_in_secret_options_and_never_labdex_vars(client, cfg, monkeypatch):
    from app.config import ConfigError, expand_env

    monkeypatch.setenv("LABDEX_PASSWORD", "login-password")
    with pytest.raises(ConfigError, match="only allowed in password and token options"):
        expand_env({"address": "${NPM_PASSWORD}"}, "s")
    with pytest.raises(ConfigError, match="LABDEX_"):
        expand_env({"password": "${LABDEX_PASSWORD}"}, "s")
    assert expand_env({"password": "${NPM_PASSWORD}"}, "s") == {"password": "from-env"}


def test_unknown_options_cannot_be_set_from_the_ui(client, cfg):
    data = _get(client)
    linux = {
        "version": data["version"],
        "name": "fredy",
        "type": "linux",
        "options": {"host": "10.0.10.30", "user": "labdex", "known_hosts_file": "/x/labdex.db"},
    }
    r = client.put("/api/config/sources/_new", json=linux)
    assert r.status_code == 422 and "known_hosts_file" in r.json()["detail"]

    linux["options"] = {"host": "10.0.10.30", "user": "labdex", "key_file": "/etc/shadow"}
    r = client.put("/api/config/sources/_new", json=linux)
    assert r.status_code == 422 and "key_file" in r.json()["detail"]

    linux["options"]["key_file"] = str(cfg.parent / "ssh" / "id_ed25519")
    assert client.put("/api/config/sources/_new", json=linux).status_code == 200


def test_hand_written_extras_are_kept_but_not_changed(client, cfg):
    # known_hosts_file is an option only config.yaml sets: Labdex writes to that file.
    linux = (
        "  - name: nas\n    type: linux\n    options:\n      host: 10.0.10.30\n"
        "      user: labdex\n      known_hosts_file: /data/ssh/kh\n"
    )
    cfg.write_text(ORIGINAL.replace("\n# Height", linux + "\n# Height", 1))
    data = _get(client)
    nas = next(s for s in data["sources"] if s["name"] == "nas")
    assert nas["options"]["known_hosts_file"] == "/data/ssh/kh"
    body = {"version": data["version"], "name": "nas", "type": "linux"}
    changed = {**nas["options"], "known_hosts_file": "/data/labdex.db"}
    r = client.put("/api/config/sources/nas", json={**body, "options": changed})
    assert r.status_code == 200, r.text
    nas_options = next(s for s in settings.load_sources() if s.name == "nas").options
    assert nas_options["known_hosts_file"] == "/data/ssh/kh"


def test_unknown_option_is_named(client, cfg):
    data = _get(client)
    pve = data["sources"][0]
    body = {"version": data["version"], "name": "pve", "type": "proxmox"}
    r = client.put(
        "/api/config/sources/pve", json={**body, "options": {**pve["options"], "hots": "x"}}
    )
    assert r.status_code == 422
    assert "options.hots" in r.json()["detail"]


def test_export_dir_from_the_ui_only_inside_the_data_dir(client, cfg):
    v = _get(client)["version"]
    value = {"dir": "/etc", "git": {"commit": True, "push": False, "message": "m"}}
    r = client.put("/api/config/export", json={"version": v, "value": value})
    assert r.status_code == 422 and "export.dir" in r.json()["detail"]


def test_config_is_not_readable_without_edit_right(client, cfg, monkeypatch):
    cfg.write_text(ORIGINAL.replace("http://10.0.10.21:81", "http://admin:pw123@10.0.10.21:81"))
    assert "pw123" not in str(_get(client))
    monkeypatch.setattr(settings, "config_edit", False)
    data = _get(client)
    assert data["sources"] == [] and "10.0.10.5" not in str(data)
    assert client.get("/api/config/ssh-key").status_code == 403


def test_masked_url_sent_back_keeps_the_stored_one(client, cfg):
    cfg.write_text(ORIGINAL.replace("http://10.0.10.21:81", "http://admin:pw123@10.0.10.21:81"))
    data = _get(client)
    npm = data["sources"][1]
    body = {"version": data["version"], "name": "npm", "type": npm["type"]}
    r = client.put("/api/config/sources/npm", json={**body, "options": npm["options"]})
    assert r.status_code == 200, r.text
    assert "admin:pw123@" in cfg.read_text()


def test_changed_url_needs_optional_password_again(client, cfg):
    cfg.write_text(
        ORIGINAL.replace(
            "# Height of my rack",
            "  - name: dns\n    type: pihole\n    options:\n"
            "      url: http://10.0.10.3\n      password: made-up-pw\n\n# Height of my rack",
        )
    )
    data = _get(client)
    dns = next(s for s in data["sources"] if s["name"] == "dns")
    body = {"version": data["version"], "name": "dns", "type": "pihole"}
    body["options"] = {**dns["options"], "url": "http://203.0.113.9"}
    r = client.put("/api/config/sources/dns", json=body)
    assert r.status_code == 422
    assert "password: enter it again or remove it, url changed" in r.json()["detail"]
    assert "203.0.113.9" not in cfg.read_text()

    r = client.put("/api/config/sources/dns", json={**body, "secrets": {"password": None}})
    assert r.status_code == 200, r.text
    assert "made-up-pw" not in cfg.read_text()


def test_unknown_secret_option_cannot_be_added(client, cfg):
    data = _get(client)
    pve = data["sources"][0]
    body = {"version": data["version"], "name": "pve", "type": "proxmox"}
    body["options"] = pve["options"]
    body["secrets"] = {"custom_api_key": "made-up"}
    r = client.put("/api/config/sources/pve", json=body)
    assert r.status_code == 422
    assert "custom_api_key: not a known option" in r.json()["detail"]
    assert "custom_api_key" not in cfg.read_text()


def _put_pve(client, cfg, **extra):
    data = _get(client)
    body = {"version": data["version"], "name": "pve", "type": "proxmox"}
    body["options"] = data["sources"][0]["options"]
    body.update(extra)
    return client.put("/api/config/sources/pve", json=body)


def test_unknown_secret_option_is_refused_not_changed(client, cfg):
    cfg.write_text(
        ORIGINAL.replace(
            "      verify_ssl: false\n",
            "      verify_ssl: false\n      custom_api_key: old-value\n",
            1,
        )
    )
    before = cfg.read_text()
    r = _put_pve(client, cfg, secrets={"custom_api_key": "changed"})
    # Not an option of the type (#133): the file cannot be saved until it is removed by hand,
    # and the UI never writes the new value.
    assert r.status_code == 422 and "options.custom_api_key" in r.json()["detail"]
    assert cfg.read_text() == before


def test_disabled_as_yaml11_no_stays_disabled(client, cfg):
    cfg.write_text(
        ORIGINAL.replace("    type: proxmox\n", "    type: proxmox\n    enabled: no\n", 1)
    )
    data = _get(client)
    assert data["sources"][0]["enabled"] is False
    body = {"version": data["version"], "name": "pve", "type": "proxmox", "enabled": False}
    body["options"] = data["sources"][0]["options"]
    assert client.put("/api/config/sources/pve", json=body).status_code == 200
    assert settings.load_sources()[0].enabled is False


def test_edit_of_aliased_options_leaves_the_sibling_alone(client, cfg):
    cfg.write_text(
        "sources:\n"
        "  - name: a\n    type: linux\n    options: &opts\n      host: h1\n      user: u\n"
        "  - name: b\n    type: linux\n    options: *opts\n"
    )
    data = _get(client)
    body = {"version": data["version"], "name": "a", "type": "linux"}
    body["options"] = {**data["sources"][0]["options"], "user": "other"}
    r = client.put("/api/config/sources/a", json=body)
    assert r.status_code == 200, r.text
    a, b = settings.load_sources()
    assert a.options["user"] == "other" and b.options["user"] == "u"


def test_inline_comment_of_last_key_survives_an_edit(client, cfg):
    cfg.write_text(ORIGINAL.replace('${NPM_PASSWORD}"', '${NPM_PASSWORD}"  # keep this note', 1))
    data = _get(client)
    npm = data["sources"][1]
    body = {"version": data["version"], "name": "npm", "type": "nginx_proxy_manager"}
    body["options"] = {**npm["options"], "email": "docs@example.com"}
    assert client.put("/api/config/sources/npm", json=body).status_code == 200
    text = cfg.read_text()
    assert "# keep this note" in text and "# Height of my rack" in text


def test_backup_is_private_and_replaced_whole(client, cfg):
    cfg.chmod(0o600)
    assert _put_pve(client, cfg).status_code == 200
    bak = cfg.parent / "config.yaml.bak"
    assert bak.read_text() == ORIGINAL and bak.stat().st_mode & 0o777 == 0o600
    assert not list(cfg.parent.glob(".config-*"))


def test_ssh_key_lost_public_half_is_recreated(client, cfg):
    key = client.post("/api/config/ssh-key").json()["public_key"]
    (cfg.parent / "ssh" / "id_ed25519.pub").unlink()
    assert client.post("/api/config/ssh-key").json()["public_key"] == key


def test_path_map_from_the_ui_must_point_under_hostfs(client, cfg):
    data = _get(client)
    body = {"version": data["version"], "name": "d", "type": "docker"}
    body["options"] = {"url": "tcp://10.0.10.21:2375", "path_map": {"/": "/data"}}
    r = client.put("/api/config/sources/_new", json=body)
    assert r.status_code == 422 and "must be inside /hostfs" in r.json()["detail"]
    body["options"]["path_map"] = {"/srv": "/hostfs/../data"}
    assert client.put("/api/config/sources/_new", json=body).status_code == 422


def test_draft_linux_test_keeps_known_hosts_untouched(client, cfg, monkeypatch):
    import app.api.config_routes as routes

    seen = {}

    def fake(source):
        seen["file"] = source.options["known_hosts_file"]
        with open(seen["file"], "a") as fh:
            fh.write("host ssh-ed25519 AAAA\n")
        return {"ok": True, "entities": 0, "relations": 0, "kinds": {}, "seconds": 0}

    monkeypatch.setattr(routes, "test_source", fake)
    known = cfg.parent / "ssh" / "known_hosts"
    known.parent.mkdir()
    known.write_text("old\n")
    body = {"original": None, "name": "h", "type": "linux", "options": {"host": "h1", "user": "u"}}
    r = client.post("/api/config/test", json=body)
    assert r.status_code == 200, r.text
    assert seen["file"] != str(known) and known.read_text() == "old\n"


def test_unknown_secret_is_not_carried_to_a_new_host(client, cfg):
    cfg.write_text(
        ORIGINAL.replace(
            "      verify_ssl: false\n",
            "      verify_ssl: false\n      custom_api_key: old-value\n",
            1,
        )
    )
    data = _get(client)
    body = {"version": data["version"], "name": "pve", "type": "proxmox"}
    body["options"] = {**data["sources"][0]["options"], "host": "10.0.10.6"}
    body["secrets"] = {"token_value": "new-token", "custom_api_key": "anything"}
    r = client.put("/api/config/sources/pve", json=body)
    assert r.status_code == 422 and "custom_api_key" in r.json()["detail"]
    body["secrets"]["custom_api_key"] = None
    assert client.put("/api/config/sources/pve", json=body).status_code == 200
    assert "custom_api_key" not in settings.load_sources()[0].options


def test_ui_env_refs_only_labdex_secret_vars(client, cfg, monkeypatch):
    from app.config import expand_env

    monkeypatch.setenv("OTHER_DB_PASSWORD", "not-for-labdex")
    monkeypatch.setenv("LABDEX_SECRET_PVE", "pve-token")
    r = _put_pve(client, cfg, secrets={"token_value": "${OTHER_DB_PASSWORD}"})
    assert r.status_code == 422 and "LABDEX_SECRET_" in r.json()["detail"]
    r = _put_pve(client, cfg, secrets={"token_value": "${LABDEX_SECRET_PVE}"})
    assert r.status_code == 200, r.text
    assert expand_env(settings.load_sources()[0].options, "s")["token_value"] == "pve-token"
    # A reference written by hand stays usable and is kept on edit.
    assert _put_pve(client, cfg).status_code == 200
    assert "${NPM_PASSWORD}" in cfg.read_text()


def test_failed_public_key_rewrite_leaves_nothing_and_retry_works(client, cfg, monkeypatch):
    import os

    import app.core.config_edit as ce

    key = client.post("/api/config/ssh-key").json()["public_key"]
    pub = cfg.parent / "ssh" / "id_ed25519.pub"
    pub.unlink()
    real = os.replace

    def broken(src, dst):
        if str(dst).endswith(".pub"):
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(ce.os, "replace", broken)
    with pytest.raises(OSError):
        ce.ssh_key(cfg.parent, create=True)
    assert not pub.exists() and not list((cfg.parent / "ssh").glob(".pub-*"))
    monkeypatch.setattr(ce.os, "replace", real)
    assert client.post("/api/config/ssh-key").json()["public_key"] == key
