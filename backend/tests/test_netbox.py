import csv
import io
import zipfile

from homelab import Homelab

from app.core.analysis.devices import add_relation, save_device
from app.core.output.netbox import build_tables, netbox_zip
from app.kinds import Rel


def small_lab(session):
    lab = Homelab(session)
    pve = lab.add(
        "node",
        "pve1",
        source="proxmox",
        status="online",
        node_network={
            "interfaces": [
                {"name": "vmbr0", "kind": "bridge", "addresses": ["10.0.10.5/24"], "gateway": "x"},
                {"name": "vmbr0.20", "kind": "vlan", "addresses": ["10.0.20.5/25"]},
            ]
        },
    )
    vm = lab.add(
        "vm",
        "docker-01",
        pve,
        source="proxmox",
        status="running",
        cores=4,
        memory_mb="8192",
        ips=["10.0.10.21", "192.168.7.7", "fd00::21"],
        net={"net0": "virtio=x,bridge=vmbr0"},
        guest={"settings": {"sockets": "2"}, "disks": [{"size_gb": 64.0}, {"size_gb": 0.5}, {}]},
    )
    lab.add("lxc", "adguard", pve, source="proxmox", status="stopped", cores=1, memory_mb=512)
    docker = lab.add("docker_host", "docker-01", vm, source="docker", address="10.0.10.21")
    lab.add(
        "container",
        "dns",
        docker,
        network={"ports": ["0.0.0.0:53->53/udp", "0.0.0.0:53->53/tcp", "127.0.0.1:99->99/tcp"]},
    )
    lab.add(
        "linux_host",
        "nas",
        address="10.0.10.9",
        listening_ports=[
            {"address": "0.0.0.0", "port": 22, "process": "sshd"},
            {"address": "127.0.0.1", "port": 25, "process": "master"},
        ],
    )
    return lab


def rows(tables, name):
    return next(t for n, t in tables if n.endswith(name))


def test_nodes_and_physical_hosts_are_devices_and_guests_are_vms(session):
    tables = build_tables(small_lab(session).inventory())
    devices = {d["name"]: d for d in rows(tables, "devices.csv")}
    assert set(devices) == {"pve1", "nas"}
    assert devices["pve1"]["cluster"] == "proxmox" and devices["nas"]["cluster"] == ""
    assert {d["site"] for d in devices.values()} == {"Homelab"}
    vms = {v["name"]: v for v in rows(tables, "virtual-machines.csv")}
    assert vms["docker-01"] | {"description": ""} == {
        "name": "docker-01",
        "status": "active",
        "cluster": "proxmox",
        "device": "pve1",
        "role": "Virtual machine",
        "vcpus": 8,
        "memory": 8192,
        "disk": 66048,
        "description": "",
    }
    assert vms["adguard"]["status"] == "offline"
    assert vms["adguard"]["role"] == "LXC container"


def test_addresses_have_the_prefix_of_a_known_network(session):
    tables = build_tables(small_lab(session).inventory())
    found = {a["address"]: a for a in rows(tables, "ip-addresses.csv")}
    assert set(found) == {
        "10.0.10.5/24",
        "10.0.20.5/25",
        "10.0.10.21/24",
        "192.168.7.7/32",
        "fd00::21/128",
        "10.0.10.9/24",
    }
    vm = found["10.0.10.21/24"]
    assert (vm["virtual_machine"], vm["device"], vm["interface"]) == ("docker-01", "", "net0")
    assert found["10.0.20.5/25"]["interface"] == "vmbr0.20"
    primary = {a for a, row in found.items() if row["is_primary"] == "true"}
    assert primary == {"10.0.10.5/24", "10.0.10.21/24", "fd00::21/128", "10.0.10.9/24"}


def test_address_of_two_machines_has_no_owner(session):
    lab = Homelab(session)
    lab.add("vm", "a", ips=["10.0.0.1"])
    lab.add("vm", "b", ips=["10.0.0.1"])
    [row] = rows(build_tables(lab.inventory()), "ip-addresses.csv")
    assert row["virtual_machine"] == row["interface"] == row["is_primary"] == ""
    assert "a, b" in row["description"]


def test_reachable_ports_are_services(session):
    services = rows(build_tables(small_lab(session).inventory()), "services.csv")
    assert [
        (s["parent_object_type"], s["parent"], s["name"], s["port_mappings"]) for s in services
    ] == [
        ("virtualization.virtualmachine", "docker-01", "dns", "tcp/53,udp/53"),
        ("dcim.device", "nas", "sshd", "tcp/22"),
    ]


def test_devices_entered_by_hand_are_devices(session):
    lab = Homelab(session)
    save_device(session, None, "Switch", "switch", ips=["10.0.0.2"], links=[])
    tables = build_tables(lab.inventory())
    [device] = rows(tables, "devices.csv")
    assert (device["name"], device["role"], device["device_type"]) == ("Switch", "Switch", "Switch")
    assert device["role"] in {r["name"] for r in rows(tables, "device-roles.csv")}


def test_device_that_runs_on_a_vm_is_that_vm(session):
    """As on the network page: a NAS entered by hand that is a VM is not a second machine."""
    lab = Homelab(session)
    vm = lab.add("vm", "truenas", ips=["10.0.0.5"])
    nas = save_device(session, None, "NAS", "nas", ips=["10.0.0.5", "10.0.0.6"], links=[])
    add_relation(session, nas.entity_id, vm.id, Rel.RUNS_ON)
    session.flush()
    tables = build_tables(lab.inventory())
    assert rows(tables, "devices.csv") == []
    addresses = {a["address"]: a["virtual_machine"] for a in rows(tables, "ip-addresses.csv")}
    assert addresses == {"10.0.0.5/32": "truenas", "10.0.0.6/32": "truenas"}


def test_everything_a_row_names_is_in_an_earlier_file(session):
    tables = dict(build_tables(small_lab(session).inventory()))
    names = {}
    refers = {
        "site": "sites",
        "manufacturer": "manufacturers",
        "device_type": "device-types",
        "role": "device-roles",
        "cluster": "clusters",
        "type": "cluster-types",
        "device": "devices",
        "virtual_machine": "virtual-machines",
    }
    for file, table in tables.items():
        for row in table:
            for column, target in refers.items():
                if column == "type" and "clusters" not in file:
                    continue
                if row.get(column):
                    assert row[column] in names[target], (file, column, row[column])
        names[file[3:].removesuffix(".csv")] = {r.get("name") or r.get("model") for r in table}


def test_long_and_equal_names_stay_unique(session):
    lab = Homelab(session)
    for i in range(3):
        lab.add("vm", "x" * 80, external_id=str(100 + i))
    names = [v["name"] for v in rows(build_tables(lab.inventory()), "virtual-machines.csv")]
    assert len(set(names)) == 3 and max(map(len, names)) <= 64


def test_zip_has_csv_files_that_a_spreadsheet_cannot_run(session):
    lab = Homelab(session, status="partial")
    lab.add("vm", "=1+1", ips=["10.0.0.1"])
    data = netbox_zip(lab.inventory())
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        files = {n: zf.read(n).decode() for n in zf.namelist()}
    assert "could not read every source" in files["README.txt"]
    vm = next(csv.DictReader(io.StringIO(files["09-virtual-machines.csv"])))
    ip = next(csv.DictReader(io.StringIO(files["11-ip-addresses.csv"])))
    assert vm["name"] == ip["virtual_machine"] == "'=1+1"
    # An empty table is left out: NetBox refuses a file without rows.
    assert "07-devices.csv" not in files and "12-services.csv" not in files
    for name in files:
        assert name == "README.txt" or name in files["README.txt"]


def test_download_on_demo(client):
    r = client.get("/api/export/netbox.zip")
    assert r.status_code == 200
    assert 'filename="labdex-netbox.zip"' in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert "docker-01" in zf.read("09-virtual-machines.csv").decode()


def test_nothing_to_export(engine):
    from fastapi.testclient import TestClient

    from app.main import app

    assert TestClient(app).get("/api/export/netbox.zip").status_code == 404
