import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

import paramiko
import pytest

from app.collectors.base import CollectedEntity
from app.collectors.linux import (
    FACTS_SCRIPT,
    LinuxCollector,
    facts_script,
    mask_unit_line,
    parse_cat,
    parse_cpus,
    parse_facts,
    parse_memory_bytes,
    parse_pid_units,
    parse_show,
    parse_ss,
    ssh_runner,
)
from app.config import SourceConfig
from app.core.scan.matcher import match
from app.masking import MASK

FACTS = """nas01
@@LABDEX@@
PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"
ID=debian
@@LABDEX@@
6.1.0-28-amd64
@@LABDEX@@
cron.service loaded active running Regular background program processing daemon
paperless.service loaded active running Paperless webserver
@@LABDEX@@
LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*
LISTEN 0 128 127.0.0.1:8000 0.0.0.0:*
@@LABDEX@@
LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*
LISTEN 0 128 127.0.0.1:8000 0.0.0.0:* users:(("gunicorn",pid=812,fd=5))
LISTEN 0 128 [::]:9000 [::]:*
@@LABDEX@@
borgbackup
docker-ce
vim
@@LABDEX@@
4
@@LABDEX@@
MemTotal:       16316332 kB
"""

SHOW = """Id=cron.service
Description=Regular background program processing daemon
ExecStart={ path=/usr/sbin/cron ; argv[]=/usr/sbin/cron -f $EXTRA_OPTS ; ignore_errors=no }
User=
FragmentPath=/lib/systemd/system/cron.service
MainPID=501
UnitFileState=enabled
Restart=on-failure

Id=paperless.service
Description=Paperless webserver
ExecStart={ path=/opt/paperless/venv/bin/gunicorn ; argv[]=/opt/paperless/venv/bin/gunicorn paperless.wsgi ; }
User=paperless
WorkingDirectory=/opt/paperless/src
FragmentPath=/etc/systemd/system/paperless.service
MainPID=812
UnitFileState=enabled
Restart=always
"""

CAT = """# /lib/systemd/system/cron.service
[Unit]
Description=Regular background program processing daemon

# /etc/systemd/system/paperless.service
[Service]
User=paperless
Environment=PAPERLESS_SECRET_KEY=hunter2 PAPERLESS_URL=https://docs.home
ExecStart=/opt/paperless/venv/bin/gunicorn paperless.wsgi

# /etc/systemd/system/paperless.service.d/override.conf
[Service]
Environment="DB_PASSWORD=also secret"
"""


def fake_runner(source):
    def run(cmd):
        if cmd == FACTS_SCRIPT:
            return FACTS
        if cmd.startswith("systemctl show"):
            assert "cron.service paperless.service" in cmd
            return SHOW
        if cmd.startswith("systemctl cat"):
            return CAT
        if cmd.startswith("for p in "):
            assert cmd.startswith("for p in 812;")
            return "812 paperless.service\n"
        raise AssertionError(cmd)

    return run


def test_parse_facts():
    f = parse_facts(FACTS)
    assert f["hostname"] == "nas01"
    assert f["os"] == "Debian GNU/Linux 12 (bookworm)"
    assert f["units"] == ["cron.service", "paperless.service"]
    assert f["packages"] == ["borgbackup", "docker-ce", "vim"]
    assert {p["port"] for p in f["ports"]} == {22, 8000, 9000}
    assert f["cpus"] == 4
    assert f["memory_bytes"] == 16316332 * 1024


def test_parse_facts_with_empty_sections():
    # e.g. a container without systemd or ss: sections are empty, not shifted
    f = parse_facts(
        "box\n@@LABDEX@@\nPRETTY_NAME=X\n@@LABDEX@@\n6.1\n@@LABDEX@@\n@@LABDEX@@\n"
        "@@LABDEX@@\n@@LABDEX@@\nvim\n"
    )
    assert f["units"] == [] and f["ports"] == [] and f["packages"] == ["vim"]
    assert f["kernel"] == "6.1"
    assert f["cpus"] is None and f["memory_bytes"] is None


def test_unusable_cpu_and_memory_output_is_left_out():
    assert parse_cpus("") is None
    assert parse_cpus("nproc: command not found") is None
    assert parse_cpus("0") is None
    assert parse_cpus("-2") is None
    assert parse_memory_bytes("") is None
    assert parse_memory_bytes("MemFree:       1024 kB") is None
    assert parse_memory_bytes("MemTotal:      nope kB") is None
    assert parse_memory_bytes("MemTotal:       0 kB") is None


def test_parse_ss_ipv6_and_process():
    ports = parse_ss('LISTEN 0 128 [::]:9000 [::]:* users:(("minio",pid=7,fd=3))')
    assert ports == [{"address": "::", "port": 9000, "process": "minio", "pid": 7}]


def test_parse_show_blocks():
    units = parse_show(SHOW)
    assert units["paperless.service"]["User"] == "paperless"
    assert units["cron.service"]["MainPID"] == "501"


def test_mask_unit_line():
    assert (
        mask_unit_line("Environment=API_TOKEN=x TZ=UTC") == f"Environment=API_TOKEN={MASK} TZ=UTC"
    )
    assert mask_unit_line('Environment="DB_PASSWORD=a b"') == f"Environment=DB_PASSWORD={MASK}"
    assert mask_unit_line("ExecStart=/bin/true") == "ExecStart=/bin/true"


def test_parse_cat_groups_dropins_and_masks():
    files = parse_cat(CAT)
    paperless = files["paperless.service"]
    assert [f["path"] for f in paperless] == [
        "/etc/systemd/system/paperless.service",
        "/etc/systemd/system/paperless.service.d/override.conf",
    ]
    text = "".join(f["content"] for f in paperless)
    assert "hunter2" not in text and "also secret" not in text
    assert "PAPERLESS_URL=https://docs.home" in text


def test_collect_end_to_end():
    source = SourceConfig(
        name="nas", type="linux", options={"host": "10.0.10.30", "user": "labdex"}
    )
    collector = LinuxCollector(runner_factory=fake_runner)
    host, paperless = collector.collect(source).entities  # cron: package unit, no port
    source.options["include_all_services"] = True
    result = collector.collect(source)
    host, cron, paperless = result.entities
    assert host.kind == "linux_host" and host.attributes["address"] == "10.0.10.30"
    assert host.attributes["cpus"] == 4
    assert host.attributes["memory_bytes"] == 16316332 * 1024
    assert cron.attributes["unit"]["origin"] == "package"
    assert paperless.attributes["unit"]["origin"] == "custom"
    assert (
        paperless.attributes["runtime"]["exec_start"]
        == "/opt/paperless/venv/bin/gunicorn paperless.wsgi"
    )
    assert paperless.attributes["runtime"]["user"] == "paperless"
    assert paperless.attributes["runtime"]["ports"] == ["127.0.0.1:8000"]
    assert cron.attributes["runtime"]["user"] == "root"
    assert len(result.relations) == 2


@pytest.mark.parametrize("fails", [False, True])
def test_connection_is_closed_after_reading(fails):
    closed = []

    def factory(source):
        answer = fake_runner(source)

        def run(cmd):
            if fails:
                raise TimeoutError("no answer")
            return answer(cmd)

        run.close = lambda: closed.append(source.name)
        return run

    source = SourceConfig(
        name="nas", type="linux", options={"host": "10.0.10.30", "user": "labdex"}
    )
    with pytest.raises(TimeoutError) if fails else nullcontext():
        LinuxCollector(runner_factory=factory).collect(source)
    assert closed == ["nas"]


def test_ssh_connection_can_be_closed(tmp_path, monkeypatch):
    closed = []
    monkeypatch.setattr("app.collectors.linux.settings.data_dir", tmp_path)
    monkeypatch.setattr("paramiko.SSHClient.close", lambda self: closed.append(True))
    source = SourceConfig(
        name="nas", type="linux", options={"host": "10.0.10.30", "user": "labdex"}
    )
    monkeypatch.setattr("paramiko.SSHClient.connect", lambda self, *a, **kw: None)
    ssh_runner(source).close()
    assert closed == [True]

    def refuse(self, *args, **kwargs):
        raise PermissionError("login refused")

    monkeypatch.setattr("paramiko.SSHClient.connect", refuse)
    with pytest.raises(PermissionError):
        ssh_runner(source)
    assert closed == [True, True]


def test_matcher_chains_docker_host_to_linux_host_to_vm():
    vm = CollectedEntity("vm", "101", "nas01", {"ips": ["10.0.10.30"]})
    linux = CollectedEntity("linux_host", "nas01", "nas01", {"address": "10.0.10.30"})
    docker = CollectedEntity("docker_host", "nas01", "nas01", {"address": "10.0.10.30"})
    links = match([("pve", vm), ("nas", linux), ("dock", docker)])
    assert (("nas", "linux_host", "nas01"), ("pve", "vm", "101"), "runs_on") in links
    assert (("dock", "docker_host", "nas01"), ("nas", "linux_host", "nas01"), "runs_on") in links
    assert len(links) == 2


def test_sudo_ss_is_opt_in():
    assert "sudo" not in FACTS_SCRIPT
    script = facts_script(True)
    assert "sudo -n /usr/bin/ss -tlnpH" in script and script.count(
        "@@LABDEX@@"
    ) == FACTS_SCRIPT.count("@@LABDEX@@")


def test_port_of_a_child_process_belongs_to_its_unit():
    # `yarn start` (MainPID 812) starts node (pid 900), which listens; the cgroup links them.
    facts = FACTS.replace('gunicorn",pid=812', 'node",pid=900')

    def run(cmd):
        if cmd == FACTS_SCRIPT:
            return facts
        if cmd.startswith("for p in "):
            return "900 paperless.service\n"
        return fake_runner(None)(cmd)

    source = SourceConfig(
        name="nas", type="linux", options={"host": "10.0.10.30", "user": "labdex"}
    )
    _, paperless = LinuxCollector(runner_factory=lambda s: run).collect(source).entities
    assert paperless.attributes["runtime"]["ports"] == ["127.0.0.1:8000"]


def test_collect_leaves_cpus_and_memory_out_when_output_is_empty():
    facts = FACTS.replace("4\n@@LABDEX@@\nMemTotal:       16316332 kB", "\n@@LABDEX@@\n")

    def run(cmd):
        if cmd == FACTS_SCRIPT:
            return facts
        return fake_runner(None)(cmd)

    source = SourceConfig(
        name="nas", type="linux", options={"host": "10.0.10.30", "user": "labdex"}
    )
    host = LinuxCollector(runner_factory=lambda s: run).collect(source).entities[0]
    assert "cpus" not in host.attributes
    assert "memory_bytes" not in host.attributes


def test_parse_pid_units_skips_pids_outside_a_service():
    assert parse_pid_units("900 paperless.service\n901 \nbad line here\n") == {
        900: "paperless.service"
    }


def test_hosts_read_at_the_same_time_keep_each_others_keys(tmp_path, monkeypatch):
    """A lost key would be trusted on first use again, even if the host changed."""
    known_hosts = tmp_path / "known_hosts"
    names = [f"10.0.10.{i}" for i in range(1, 9)]
    all_connecting = threading.Barrier(len(names), timeout=5)

    def connect(self, host, **_):
        self._transport = paramiko.Transport(socket.socket())  # never started, only logs
        all_connecting.wait()  # everyone has read the file before anyone writes it
        self._policy.missing_host_key(self, host, paramiko.ECDSAKey.generate())

    monkeypatch.setattr(paramiko.SSHClient, "connect", connect)
    options = {"user": "labdex", "known_hosts_file": str(known_hosts)}
    with ThreadPoolExecutor(len(names)) as pool:
        sources = [
            SourceConfig(name=n, type="linux", options={"host": n, **options}) for n in names
        ]
        list(pool.map(ssh_runner, sources))
    assert sorted(line.split()[0] for line in known_hosts.read_text().splitlines()) == names
