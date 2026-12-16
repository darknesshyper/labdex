from app.collectors.base import CollectedEntity
from app.core.masking import MASK, mask_env
from app.core.matcher import match


def test_mask_env_hides_secrets_only():
    masked = mask_env({"DB_PASSWORD": "hunter2", "API_TOKEN": "x", "TZ": "Europe/Berlin"})
    assert masked == {"API_TOKEN": MASK, "DB_PASSWORD": MASK, "TZ": "Europe/Berlin"}


def test_matcher_links_docker_host_to_vm_by_ip():
    vm = CollectedEntity("vm", "101", "docker-01", {"ips": ["10.0.0.5"]})
    host = CollectedEntity("docker_host", "dh", "something", {"address": "10.0.0.5"})
    assert match([("pve", vm), ("dock", host)]) == [
        (("dock", "docker_host", "dh"), ("pve", "vm", "101"), "runs_on")
    ]
