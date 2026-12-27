import re

import pytest
import yaml
from homelab import Homelab

from app.core.analysis.devices import add_relation, save_device
from app.core.output.ansible import ansible_yaml, build_inventory
from app.kinds import Rel


def groups(data):
    return {name: sorted(g["hosts"]) for name, g in data["all"]["children"].items()}


def test_machines_are_grouped_by_kind_node_and_compose_project(session):
    lab = Homelab(session)
    pve = lab.add(
        "node",
        "pve1",
        node_network={
            "interfaces": [
                {"name": "vmbr1", "addresses": ["10.0.20.5/24"], "gateway": None},
                {"name": "vmbr0", "addresses": ["10.0.10.5/24"], "gateway": "10.0.10.1"},
            ]
        },
    )
    vm = lab.add("vm", "docker-01", pve, status="running", ips=["10.0.10.21"])
    lab.add("lxc", "adguard", pve, status="stopped", ips=["10.0.10.2"])
    linux = lab.add("linux_host", "docker-01.lan", vm, address="docker-01.lan")
    docker = lab.add("docker_host", "docker-01", linux, address="10.0.10.21")
    lab.add("container", "web", docker, compose={"project": "my-photos"})
    lab.add("linux_host", "nas", address="10.0.10.9")

    data = build_inventory(lab.inventory())

    assert groups(data) == {
        "proxmox_nodes": ["pve1"],
        "vms": ["docker-01"],
        "lxcs": ["adguard"],
        "docker_hosts": ["docker-01"],
        "linux_hosts": ["docker-01", "nas"],
        "not_running": ["adguard"],
        "node_pve1": ["adguard", "docker-01"],
        "compose_my_photos": ["docker-01"],
    }
    # The address Labdex itself uses over SSH wins, then the one of the interface with a gateway.
    assert data["all"]["hosts"] == {
        "pve1": {"ansible_host": "10.0.10.5"},
        "docker-01": {"ansible_host": "docker-01.lan"},
        "adguard": {"ansible_host": "10.0.10.2"},
        "nas": {"ansible_host": "10.0.10.9"},
    }


def test_host_on_a_proxmox_node_belongs_to_the_node(session):
    lab = Homelab(session)
    lab.add("node", "pve1", status="online")
    host = lab.add("docker_host", "PVE1.lan", address="10.0.10.5")
    lab.add("container", "web", host, compose={"project": "web"})
    data = build_inventory(lab.inventory())
    assert data["all"]["hosts"] == {"pve1": {"ansible_host": "10.0.10.5"}}
    assert groups(data)["docker_hosts"] == groups(data)["compose_web"] == ["pve1"]


def test_docker_host_on_a_device_entered_by_hand_is_a_host(session):
    lab = Homelab(session)
    docker = lab.add("docker_host", "nas-docker", address="10.0.0.5")
    nas = save_device(session, None, "NAS", "nas", ips=["10.0.0.9"], links=[])
    save_device(session, None, "UPS", "ups", ips=["10.0.0.7"], links=[])
    add_relation(session, docker.id, nas.entity_id, Rel.RUNS_ON)
    session.flush()
    data = build_inventory(lab.inventory())
    assert data["all"]["hosts"] == {"NAS": {"ansible_host": "10.0.0.5"}}
    assert groups(data) == {"docker_hosts": ["NAS"]}


def test_address_entered_by_hand_counts_when_the_vm_has_none(session):
    lab = Homelab(session)
    vm = lab.add("vm", "truenas")
    nas = save_device(session, None, "NAS", "nas", ips=["10.0.0.5"], links=[])
    add_relation(session, nas.entity_id, vm.id, Rel.RUNS_ON)
    session.flush()
    hosts = build_inventory(lab.inventory())["all"]["hosts"]
    assert hosts == {"truenas": {"ansible_host": "10.0.0.5"}}


def test_same_names_stay_apart_whatever_the_order(session):
    lab = Homelab(session)
    lab.add("vm", "web", external_id="101")
    lab.add("vm", "Web", external_id="102")
    lab.add("lxc", "db")
    names = sorted(build_inventory(lab.inventory())["all"]["hosts"])
    assert names == ["Web-102", "db", "web-101"]


def test_equal_names_of_node_and_guest(session):
    lab = Homelab(session)
    pve = lab.add("node", "pve1")
    lab.add("vm", "pve1", pve, external_id="105")
    assert set(build_inventory(lab.inventory())["all"]["hosts"]) == {"pve1-node", "pve1-105"}


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")])
def test_equal_hosts_of_two_sources_have_the_same_names_in_any_order(session, order):
    lab = Homelab(session)
    for source in order:
        lab.add("linux_host", "nas", source=source, address=f"{source}.lan")
    assert build_inventory(lab.inventory())["all"]["hosts"] == {
        "nas-linux_host-a": {"ansible_host": "a.lan"},
        "nas-linux_host-b": {"ansible_host": "b.lan"},
    }


def test_host_never_has_the_name_of_a_group(session):
    """Ansible mixes them up: a VM called "all" took the place of every other host."""
    lab = Homelab(session)
    pve = lab.add("node", "pve1")
    for name in ("all", "vms", "ungrouped", "node_pve1", "compose_web", "web"):
        lab.add("vm", name, pve)
    data = build_inventory(lab.inventory())["all"]
    assert not set(data["hosts"]) & {"all", "ungrouped", *data["children"]}
    assert {"all-host", "node_pve1-host", "web"} < set(data["hosts"])


def test_names_cannot_become_patterns_or_variables(session):
    lab = Homelab(session)
    pve = lab.add("node", "pve 1")
    lab.add("vm", "web[1:9] {{ lookup('env', 'HOME') }}", pve, ips=["10.0.0.1"])
    lab.add("vm", "???", pve)
    host = lab.add("docker_host", "x", address="{{ evil }}")
    lab.add("container", "c", host, compose={"project": "Ünï-1"})
    data = build_inventory(lab.inventory())
    assert all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", h) for h in data["all"]["hosts"])
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", g) for g in data["all"]["children"])
    assert data["all"]["hosts"]["x"] == {}


def test_address_of_labdex_itself_is_not_the_address_of_the_host(session):
    lab = Homelab(session)
    vm = lab.add("vm", "docker-01", ips=["fd00::5", "10.0.10.21"])
    lab.add("docker_host", "docker-01", vm, address="localhost")
    lab.add("linux_host", "docker-01", vm, address="127.0.0.1")
    assert build_inventory(lab.inventory())["all"]["hosts"] == {
        "docker-01": {"ansible_host": "10.0.10.21"}
    }


def test_file_says_when_a_source_is_missing(session):
    lab = Homelab(session, status="partial", errors=["pve: timed out\n- hosts: evil"])
    lab.add("linux_host", "nas", address="10.0.10.9")
    text = ansible_yaml(lab.inventory())
    assert "could not read every source" in text
    assert "evil" not in text
    assert yaml.safe_load(text)["all"]["hosts"] == {"nas": {"ansible_host": "10.0.10.9"}}


def test_download_on_demo(client):
    r = client.get("/api/export/ansible.yaml")
    assert r.status_code == 200
    assert 'filename="labdex-ansible.yaml"' in r.headers["content-disposition"]
    data = yaml.safe_load(r.text)
    assert data["all"]["hosts"]["docker-01"] == {"ansible_host": "10.0.10.21"}
    assert "docker-01" in groups(data)["compose_immich"]
    # Devices such as a UPS are not something Ansible logs in to.
    assert set(data["all"]["hosts"]) == {"pve1", "docker-01", "adguard", "nas-backup"}


def test_nothing_to_export(engine):
    from fastapi.testclient import TestClient

    from app.main import app

    # Without the lifespan there is no scan and no demo data.
    assert TestClient(app).get("/api/export/ansible.yaml").status_code == 404
