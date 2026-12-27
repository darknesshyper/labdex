"""Proxmox guest details and the recreate command for the runbook (#56 feedback)."""

from app.collectors.proxmox_guest import backup_jobs_for, guest_details
from app.core.analysis.guest import create_command, disk_for_create, has_active_backup

VM = {
    "name": "docker-01",
    "ostype": "l26",
    "cores": 4,
    "memory": 8192,
    "scsihw": "virtio-scsi-single",
    "agent": "1",
    "onboot": 1,
    "startup": "order=2,up=30",
    "scsi0": "local-lvm:vm-101-disk-0,iothread=1,size=64G",
    "efidisk0": "local-lvm:vm-101-disk-1,efitype=4m,pre-enrolled-keys=1,size=4M",
    "ide2": "local:iso/debian-12.iso,media=cdrom,size=600M",
    "net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0,tag=20,firewall=1",
    "hostpci0": "0000:01:00.0,pcie=1",
    "usb0": "host=10c4:ea60",
    "ipconfig0": "ip=10.0.10.21/24,gw=10.0.10.1",
    "cipassword": "$5$hashed",
    "digest": "abc",
    "vmgenid": "x",
    "description": "Main Docker host\npassword=hunter2",
}
LXC = {
    "hostname": "adguard",
    "ostype": "debian",
    "arch": "amd64",
    "unprivileged": 1,
    "features": "nesting=1",
    "cores": 1,
    "memory": 512,
    "swap": 512,
    "rootfs": "local-lvm:subvol-102-disk-0,size=8G",
    "mp0": "/tank/media,mp=/media,ro=1",
    "mp1": "local-lvm:subvol-102-disk-1,mp=/data,backup=1,size=100G",
    "net0": "name=eth0,bridge=vmbr0,hwaddr=BC:24:11:00:00:02,ip=dhcp,type=veth",
    "dev0": "/dev/ttyUSB0",
}


def test_disk_for_create():
    assert disk_for_create("local-lvm:vm-1-disk-0,iothread=1,size=64G") == "local-lvm:64,iothread=1"
    assert disk_for_create("local-lvm:vm-1-disk-1,efitype=4m,size=4M") == "local-lvm:1,efitype=4m"
    assert disk_for_create("tank:vm-1-disk-2,size=1T") == "tank:1024"
    assert disk_for_create("/tank/media,mp=/media") == "/tank/media,mp=/media"


def test_vm_details_group_and_drop_noise_and_secrets():
    d = guest_details("vm", VM)
    assert d["settings"]["cores"] == "4"
    assert "digest" not in str(d) and "vmgenid" not in str(d)
    assert "cipassword" not in str(d) and "$5$hashed" not in str(d)
    assert [x["key"] for x in d["disks"]] == ["efidisk0", "scsi0"]  # cdrom left out
    assert d["disks"][1]["size_gb"] == 64
    assert d["network"]["net0"].endswith("tag=20,firewall=1")
    assert set(d["passthrough"]) == {"hostpci0", "usb0"}
    assert "hunter2" not in d["notes"]


def test_vm_create_command():
    cmd = create_command("vm", "101", guest_details("vm", VM))
    assert cmd.startswith("qm create 101 \\\n  --name docker-01")
    assert "--scsi0 local-lvm:64,iothread=1" in cmd
    assert "--net0 virtio=BC:24:11:00:00:01,bridge=vmbr0,tag=20,firewall=1" in cmd
    assert "--hostpci0 0000:01:00.0,pcie=1" in cmd
    assert "--ipconfig0 ip=10.0.10.21/24,gw=10.0.10.1" in cmd
    assert "ide2" not in cmd and "cipassword" not in cmd
    assert "'order=2,up=30'" not in cmd  # no quoting needed for plain values


def test_lxc_details_and_command():
    d = guest_details("lxc", LXC)
    assert [(x["key"], x["mount"], x["bind"]) for x in d["disks"]] == [
        ("rootfs", "/", False),
        ("mp0", "/media", True),
        ("mp1", "/data", False),
    ]
    cmd = create_command("lxc", "102", d)
    assert cmd.startswith("pct create 102 <storage>:vztmpl/<template>")
    assert "--hostname adguard" in cmd
    assert "--features nesting=1" in cmd
    assert "--rootfs local-lvm:8" in cmd
    assert "--mp0 /tank/media,mp=/media,ro=1" in cmd
    assert "--mp1 local-lvm:100,mp=/data,backup=1" in cmd
    assert "--dev0 /dev/ttyUSB0" in cmd


def test_backup_jobs_for():
    jobs = [
        {"id": "all", "all": 1, "exclude": "103", "storage": "pbs", "schedule": "daily"},
        {"id": "some", "vmid": "101,102", "storage": "nas", "schedule": "sun 02:00"},
        {"id": "pool", "pool": "prod", "storage": "nas", "enabled": 0},
    ]
    assert [j["id"] for j in backup_jobs_for("101", jobs)] == ["all", "some", "pool"]
    assert [j["id"] for j in backup_jobs_for("103", jobs)] == ["pool"]
    pool = backup_jobs_for("104", jobs)[-1]
    assert pool["certain"] is False and pool["enabled"] is False


def test_has_active_backup_needs_an_enabled_certain_job():
    assert has_active_backup(None) is None  # jobs could not be read
    assert has_active_backup([]) is False
    assert has_active_backup([{"enabled": False, "certain": True}]) is False
    assert has_active_backup([{"enabled": True, "certain": False}]) is False
    assert has_active_backup([{"enabled": True, "certain": True}]) is True


def test_efi_disk_and_cloudinit_drive_survive_into_the_command():
    config = {
        "efidisk0": "local-lvm:vm-101-disk-1,efitype=4m,pre-enrolled-keys=1,size=4M",
        "ide2": "local-lvm:vm-101-cloudinit,media=cdrom",
        "ide0": "local:iso/debian.iso,media=cdrom",
        "ipconfig0": "ip=dhcp",
    }
    d = guest_details("vm", config)
    assert [x["key"] for x in d["disks"]] == ["efidisk0", "ide2"]  # install ISO left out
    cmd = create_command("vm", "101", d)
    assert "--efidisk0 local-lvm:1,efitype=4m,pre-enrolled-keys=1" in cmd
    assert "--ide2 local-lvm:cloudinit" in cmd


def test_backup_job_on_another_node_does_not_count():
    jobs = [{"id": "a", "all": 1, "node": "pve-a"}, {"id": "b", "all": 1}]
    assert [j["id"] for j in backup_jobs_for("101", jobs, "pve-b")] == ["b"]
    assert [j["id"] for j in backup_jobs_for("101", jobs, "pve-a")] == ["a", "b"]


BANNER = """<div align='center'>
  <a href='https://Helper-Scripts.com' target='_blank' rel='noopener noreferrer'>
    <img src='https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/misc/images/logo-81x112.png' alt='Logo' style='width:81px;height:112px;'/>
  </a>

  <h2 style='font-size: 24px; margin: 20px 0;'>Docker LXC</h2>

  <p style='margin: 16px 0;'>
    <a href='https://ko-fi.com/community_scripts' target='_blank' rel='noopener noreferrer'>
      <img src='https://img.shields.io/badge/&#x2615;-Buy us a coffee-blue' alt='spend Coffee' />
    </a>
  </p>

  <span style='margin: 0 10px;'>
    <i class="fa fa-github fa-fw" style="color: #f5f5f5;"></i>
    <a href='https://github.com/community-scripts/ProxmoxVE' target='_blank' rel='noopener noreferrer' style='text-decoration: none; color: #00617f;'>GitHub</a>
  </span>
</div>
"""


def test_notes_drop_community_scripts_banner():
    from app.collectors.proxmox_guest import clean_notes

    assert clean_notes(BANNER) is None
    assert (
        clean_notes(BANNER + "\nUSB stick for Zigbee on port 2") == "USB stick for Zigbee on port 2"
    )


def test_notes_strip_html_but_keep_text():
    from app.collectors.proxmox_guest import clean_notes

    assert (
        clean_notes("<b>Backup</b> &amp; restore\n\n\n\nsee wiki") == "Backup & restore\n\nsee wiki"
    )
    assert clean_notes("") is None
    assert clean_notes("plain markdown **stays**") == "plain markdown **stays**"
