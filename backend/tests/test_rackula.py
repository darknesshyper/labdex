import io
import zipfile

import yaml

from app.core.output.rackula import build_layout, distinct_hosts
from app.models import Entity


def test_layout_stacks_hosts_from_the_top():
    hosts = [
        (
            Entity(id=1, source="pve", kind="node", external_id="pve1", name="pve1"),
            {"cpus": 8, "memory_bytes": 34359738368},
        ),
        (
            Entity(id=2, source="nas", kind="linux_host", external_id="nas", name="nas01"),
            {"os": "Debian 12"},
        ),
    ]
    layout = build_layout(hosts, height=12)
    rack = layout["racks"][0]
    assert rack["height"] == 12 and rack["width"] == 19
    assert [d["position"] for d in rack["devices"]] == [72, 66]  # U12, U11 in 6ths of a U
    assert rack["devices"][0]["notes"].startswith("8 CPUs; 32 GiB RAM")
    slugs = {t["slug"] for t in layout["device_types"]}
    assert {d["device_type"] for d in rack["devices"]} == slugs
    assert all(t["category"] == "server" and t["u_height"] == 1 for t in layout["device_types"])
    assert layout["metadata"]["schema_version"] == "1.0"
    # Same machine, same placement id on the next export.
    assert build_layout(hosts)["racks"][0]["devices"][0]["id"] == rack["devices"][0]["id"]


def test_rack_grows_to_fit():
    hosts = [
        (Entity(id=i, source="s", kind="node", external_id=str(i), name=f"n{i}"), {})
        for i in range(5)
    ]
    assert build_layout(hosts, height=2)["racks"][0]["height"] == 5


def test_rackula_download_on_demo(client):
    r = client.get("/api/export/rackula.zip")
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert zf.namelist() == ["homelab/homelab.yaml"]
        layout = yaml.safe_load(zf.read("homelab/homelab.yaml"))
    # Only pve1 is physical: docker-01 and adguard run on guests.
    assert [d["name"] for d in layout["racks"][0]["devices"]] == ["pve1"]
    assert client.get("/api/export/rackula.zip", params={"height": 0}).status_code == 422


def test_host_on_a_proxmox_node_is_not_a_second_machine():
    def host(i, kind, name):
        return (Entity(id=i, source="s", kind=kind, external_id=name, name=name), {})

    hosts = [
        host(1, "node", "pve1"),
        host(2, "linux_host", "PVE1.lan"),  # scanned over SSH on the node itself
        host(3, "docker_host", "pve1"),
        host(4, "linux_host", "nas"),
        host(5, "docker_host", "docker-01"),  # runs in a VM
    ]
    kept = [e.name for e, _ in distinct_hosts(hosts, runs_on={5})]
    assert kept == ["pve1", "nas"]


def test_rack_height_from_config(client, tmp_path, monkeypatch):
    from app.config import settings

    def height():
        r = client.get("/api/export/rackula.zip")
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            return yaml.safe_load(zf.read("homelab/homelab.yaml"))["racks"][0]["height"]

    cfg = tmp_path / "config.yaml"
    monkeypatch.setattr(settings, "config_file", cfg)
    assert height() == 42  # no config file
    cfg.write_text("rack:\n  height: 12\n")
    assert height() == 12
    # ?height= still wins
    r = client.get("/api/export/rackula.zip", params={"height": 18})
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert yaml.safe_load(zf.read("homelab/homelab.yaml"))["racks"][0]["height"] == 18
    cfg.write_text("rack:\n  height: 0\n")
    r = client.get("/api/export/rackula.zip")
    assert r.status_code == 422 and "rack: height" in r.json()["detail"]
