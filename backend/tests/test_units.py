from app.collectors.base import CollectedEntity
from app.collectors.docker import container_entity
from app.core.masking import MASK, mask_env
from app.core.matcher import match


def test_mask_env_hides_secrets_only():
    masked = mask_env({"DB_PASSWORD": "hunter2", "API_TOKEN": "x", "TZ": "Europe/Berlin"})
    assert masked == {"API_TOKEN": MASK, "DB_PASSWORD": MASK, "TZ": "Europe/Berlin"}


def test_container_entity_from_inspect():
    attrs = {
        "Name": "/immich",
        "Config": {
            "Image": "immich:v1",
            "Env": ["SECRET_KEY=abc", "TZ=UTC"],
            "Labels": {"com.docker.compose.project": "immich"},
        },
        "State": {"Status": "running"},
        "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "Privileged": False},
        "NetworkSettings": {
            "Ports": {"2283/tcp": [{"HostIp": "", "HostPort": "2283"}], "5432/tcp": None},
            "Networks": {"immich_default": {}},
        },
        "Mounts": [{"Type": "bind", "Source": "/srv/photos", "Destination": "/data"}],
    }
    e = container_entity(attrs)
    assert e.external_id == "immich"
    assert e.attributes["ports"] == ["0.0.0.0:2283->2283/tcp"]
    assert e.attributes["env"] == {"SECRET_KEY": MASK, "TZ": "UTC"}
    assert e.attributes["compose_project"] == "immich"


def test_matcher_links_docker_host_to_vm_by_ip():
    vm = CollectedEntity("vm", "101", "docker-01", {"ips": ["10.0.0.5"]})
    host = CollectedEntity("docker_host", "dh", "something", {"address": "10.0.0.5"})
    assert match([("pve", vm), ("dock", host)]) == [
        (("dock", "docker_host", "dh"), ("pve", "vm", "101"), "runs_on")
    ]
