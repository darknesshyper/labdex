"""Secrets that are not behind a secret-looking name (security review, S1 and S2).

All values are made up."""

import pytest
import yaml

from app.collectors.docker import container_entity
from app.collectors.linux import _exec_start, mask_unit_line, parse_cat
from app.core.compose import OutsideMount, map_path, mask_compose, read_compose_file
from app.core.masking import MASK, is_secret_name, mask_argv, mask_env, mask_text

FAKE_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "b3BlbnNzaC1rZXktdjEAAAAAfakefakefake\n"
    "-----END OPENSSH PRIVATE KEY-----\n"
)


# --- S1: paths from Compose labels stay inside the mounted folder ---------------------------


def test_dotdot_in_label_cannot_leave_the_mount(tmp_path):
    mount = tmp_path / "hostfs" / "srv"
    mount.mkdir(parents=True)
    secret = tmp_path / "data" / "ssh"
    secret.mkdir(parents=True)
    (secret / "id_ed25519").write_text(FAKE_KEY)
    path_map = {"/srv": str(mount)}

    label = "/srv/app/../../../data/ssh/id_ed25519"
    with pytest.raises(OutsideMount):
        map_path(label, path_map)
    entry = read_compose_file(label, path_map)
    assert entry["content"] is None
    assert entry["error"] == "outside_mount"


def test_symlink_out_of_the_mount_is_refused(tmp_path):
    mount = tmp_path / "srv"
    (mount / "app").mkdir(parents=True)
    outside = tmp_path / "elsewhere.yaml"
    outside.write_text("services: {}\n")
    (mount / "app" / "compose.yaml").symlink_to(outside)

    entry = read_compose_file("/srv/app/compose.yaml", {"/srv": str(mount)})
    assert entry["error"] == "outside_mount"


def test_normal_path_still_maps(tmp_path):
    mount = tmp_path / "srv"
    assert map_path("/srv/app/compose.yaml", {"/srv": str(mount)}) == (
        mount.resolve() / "app" / "compose.yaml"
    )


def test_a_yaml_file_that_is_not_a_mapping_is_not_stored(tmp_path):
    (tmp_path / "id_ed25519").write_text(FAKE_KEY)  # a key file parses as one YAML string
    entry = read_compose_file("/srv/id_ed25519", {"/srv": str(tmp_path)})
    assert entry == {"path": "/srv/id_ed25519", "content": None, "error": "invalid_yaml"}


def test_non_utf8_compose_file_is_reported_not_raised(tmp_path):
    (tmp_path / "compose.yaml").write_bytes(b"services:\n  db:\n    image: caf\xe9\n")
    entry = read_compose_file("/srv/compose.yaml", {"/srv": str(tmp_path)})
    assert entry["error"] == "not_utf8"


# --- S2: masking of values without a secret-looking name ------------------------------------


def test_env_value_with_url_credentials():
    env = mask_env(
        {
            "DATABASE_URL": "postgres://app:s3cret@db:5432/app",
            "REDIS_URL": "redis://:s3cret@redis:6379/0",
            "TZ": "Europe/Berlin",
        }
    )
    assert "s3cret" not in str(env)
    assert env["DATABASE_URL"] == f"postgres://{MASK}@db:5432/app"
    assert env["TZ"] == "Europe/Berlin"


def test_env_names_pwd_and_dsn_are_secret_but_shell_pwd_is_not():
    env = mask_env({"MYSQL_PWD": "s3cret", "SENTRY_DSN": "https://k@o1.example/1", "PWD": "/app"})
    assert env == {"MYSQL_PWD": MASK, "PWD": "/app", "SENTRY_DSN": MASK}


def test_mask_argv_hides_the_value_after_a_secret_option():
    assert mask_argv(["redis-server", "--requirepass", "s3cret", "--port", "6379"]) == [
        "redis-server",
        "--requirepass",
        MASK,
        "--port",
        "6379",
    ]
    assert mask_argv(["app", "--db-password=s3cret"]) == ["app", f"--db-password={MASK}"]
    assert mask_argv("app --api-token s3cret") == f"app --api-token {MASK}"
    assert mask_argv(None) is None


def test_container_command_and_entrypoint_are_masked():
    attrs = {
        "Name": "/redis",
        "Config": {
            "Image": "redis:7",
            "Cmd": ["redis-server", "--requirepass", "s3cret"],
            "Entrypoint": ["sh", "-c", "exec app --token=s3cret"],
            "Env": ["CACHE_URL=redis://u:s3cret@redis/0"],
        },
    }
    entity = container_entity(attrs)
    assert "s3cret" not in str(entity.attributes)


def test_compose_command_labels_and_healthcheck_are_masked():
    text = """
services:
  redis:
    image: redis:7
    command: redis-server --requirepass s3cret
    healthcheck:
      test: ["CMD", "redis-cli", "--pass", "s3cret", "ping"]
    labels:
      - traefik.http.middlewares.auth.basicauth.users=admin:$$apr1$$fake
      - traefik.enable=true
  app:
    image: app
    command: ["app", "--db-password", "s3cret"]
    environment:
      DATABASE_URL: postgres://app:s3cret@db/app
    labels:
      traefik.http.middlewares.auth2.basicauth.users: "admin:$$apr1$$fake"
"""
    masked = mask_compose(text)
    assert "s3cret" not in masked
    assert "apr1" not in masked
    assert "traefik.enable=true" in masked
    assert "redis:7" in masked


def test_unit_files_mask_exec_start_and_urls_in_environment():
    assert mask_unit_line("ExecStart=/usr/bin/app --db-password=s3cret") == (
        f"ExecStart=/usr/bin/app --db-password={MASK}"
    )
    line = mask_unit_line('Environment="DB=postgres://app:s3cret@db/app" TZ=UTC')
    assert "s3cret" not in line and "TZ=UTC" in line
    assert mask_unit_line("Description=Auth service") == "Description=Auth service"
    files = parse_cat("# /etc/systemd/system/app.service\nExecStart=/opt/app --token s3cret\n")
    assert "s3cret" not in str(files)


def test_exec_start_attribute_is_masked():
    value = "{ path=/opt/app ; argv[]=/opt/app --api-key=s3cret ; ignore_errors=no }"
    assert mask_text(_exec_start(value) or "") == f"/opt/app --api-key={MASK}"


def test_path_values_of_key_options_survive():
    # Paths are not secrets; masking them would break the runbook.
    assert mask_unit_line("ExecStart=/usr/bin/app --tls-key /etc/app/key.pem") == (
        "ExecStart=/usr/bin/app --tls-key /etc/app/key.pem"
    )


def test_lowercase_pwd_is_a_secret():
    assert is_secret_name("pwd")
    assert not is_secret_name("PWD")
    assert mask_env({"pwd": "s3cret", "PWD": "/srv"}) == {"pwd": MASK, "PWD": "/srv"}


def test_argv_with_numbers_still_masks_secret_option():
    assert mask_argv(["app", "--db-password", 1234, "--port", 8080]) == [
        "app",
        "--db-password",
        MASK,
        "--port",
        8080,
    ]


def test_compose_list_under_secret_key_is_masked():
    out = yaml.safe_load(
        mask_compose(
            "services:\n  app:\n    x-api_keys: [made-up-1, made-up-2]\n"
            "    command: [app, --db-password, 1234]\n    ports: [80, 443]\n"
        )
    )
    app = out["services"]["app"]
    assert app["x-api_keys"] == [MASK, MASK]
    assert app["command"] == ["app", "--db-password", MASK]
    assert app["ports"] == [80, 443]


def test_argv_masks_secret_value_starting_with_a_dash():
    assert mask_argv(["redis-server", "--requirepass", "-made-up"]) == [
        "redis-server",
        "--requirepass",
        MASK,
    ]


def test_compose_mapping_under_secret_key_is_masked_but_service_names_are_not():
    out = yaml.safe_load(
        mask_compose(
            "services:\n  keycloak:\n    image: quay.io/keycloak/keycloak\n"
            "    x-credentials:\n      value: made-up\n      nested: {user: admin}\n"
        )
    )
    svc = out["services"]["keycloak"]
    assert svc["image"] == "quay.io/keycloak/keycloak"
    assert svc["x-credentials"] == {"value": MASK, "nested": {"user": MASK}}
