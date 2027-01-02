"""Reads a Linux host over SSH: systemd services, their unit files, listening ports, packages.

Uses a dedicated user without sudo. Everything here is read-only and runs as at most three
SSH commands per scan, so even small hosts are not bothered.
"""

from __future__ import annotations

import re
import shlex
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

from pydantic import Field

from app.collectors.base import CollectedEntity, CollectedRelation, CollectResult
from app.collectors.options import SourceOptions, opt, parse
from app.config import SourceConfig, settings
from app.masking import MASK, is_secret_name, mask_text

Runner = Callable[[str], str]

# Sources are read in parallel and share this file: an unguarded write could drop the key of
# another host, which would then be trusted on "first use" again.
_known_hosts_lock = threading.Lock()

SHOW_PROPS = (
    "Id,Description,ExecStart,User,Group,WorkingDirectory,FragmentPath,MainPID,"
    "ActiveEnterTimestamp,UnitFileState,Restart,EnvironmentFiles"
)
FACTS_SCRIPT = (
    "hostname; echo @@LABDEX@@; cat /etc/os-release; echo @@LABDEX@@; uname -r; echo @@LABDEX@@; "
    "systemctl list-units --type=service --state=running --no-legend --plain; echo @@LABDEX@@; "
    "ss -tlnH 2>/dev/null; echo @@LABDEX@@; ss -tlnpH 2>/dev/null; echo @@LABDEX@@; "
    "apt-mark showmanual 2>/dev/null; echo @@LABDEX@@; "
    "nproc 2>/dev/null; echo @@LABDEX@@; "
    "grep '^MemTotal:' /proc/meminfo 2>/dev/null"
)
# With `sudo_ss: true`, `ss -p` runs through sudo so ports of root services get their process.
# `sudo -n` never prompts; without a matching sudoers rule it falls back to the plain call.
SUDO_SS_PART = "ss -tlnpH 2>/dev/null;"


def facts_script(sudo_ss: bool = False) -> str:
    if not sudo_ss:
        return FACTS_SCRIPT
    return FACTS_SCRIPT.replace(
        SUDO_SS_PART, "{ sudo -n /usr/bin/ss -tlnpH 2>/dev/null || ss -tlnpH 2>/dev/null; };"
    )


# Units under these directories come from packages; the rest was written by someone.
PACKAGE_DIRS = ("/lib/systemd/", "/usr/lib/systemd/", "/run/systemd/")


class LinuxOptions(SourceOptions):
    host: str = opt(placeholder="10.0.10.30")
    user: str = opt(suggest="labdex")
    key_file: str | None = opt(None, suggest="/data/ssh/id_ed25519")
    port: int = Field(22, ge=1, le=65535)
    address: str | None = None
    trust_on_first_use: bool = True
    include_all_services: bool = False
    sudo_ss: bool = False
    # Where accepted host keys are kept; only config.yaml may move it (it is written to).
    known_hosts_file: str | None = opt(None, ui=False)


class LinuxCollector:
    type: ClassVar[str] = "linux"
    Options: ClassVar[type[SourceOptions]] = LinuxOptions

    def __init__(self, runner_factory: Callable[[SourceConfig], Runner] | None = None):
        self._runner_factory = runner_factory or ssh_runner

    def collect(self, source: SourceConfig) -> CollectResult:
        o = parse(LinuxOptions, source)
        run = self._runner_factory(source)
        try:
            return self._read(source, o, run)
        finally:
            # paramiko keeps a connection open until it is told to close it.
            getattr(run, "close", lambda: None)()

    def _read(self, source: SourceConfig, o: LinuxOptions, run: Runner) -> CollectResult:
        facts = parse_facts(run(facts_script(o.sudo_ss)))
        pids = sorted({p["pid"] for p in facts["ports"] if p["pid"]})
        facts["pid_units"] = parse_pid_units(run(pid_units_script(pids))) if pids else {}
        units = facts["units"]
        details = (
            parse_show(run(f"systemctl show -p {SHOW_PROPS} -- " + _quote(units))) if units else {}
        )
        files = (
            parse_cat(run("systemctl cat -- " + _quote(units) + " 2>/dev/null")) if units else {}
        )
        return build_result(source, facts, details, files)


def _quote(units: list[str]) -> str:
    return " ".join(shlex.quote(u) for u in units)


def ssh_runner(source: SourceConfig) -> Runner:
    """Opens one SSH connection and returns a function that runs commands on it. Its attribute
    `close` ends the connection.

    Host keys: known hosts live in the data volume. A new host is trusted on first use and
    saved; a changed key afterwards is refused (paramiko raises BadHostKeyException).
    """
    import paramiko

    o = parse(LinuxOptions, source)
    known_hosts = Path(o.known_hosts_file or settings.data_dir / "ssh" / "known_hosts")
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    known_hosts.touch(exist_ok=True)

    client = paramiko.SSHClient()
    with _known_hosts_lock:
        # Not load_host_keys(): with it, AutoAddPolicy writes the file during connect().
        client.get_host_keys().load(str(known_hosts))
    if o.trust_on_first_use:
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    else:
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        client.connect(
            o.host,
            port=o.port,
            username=o.user,
            key_filename=o.key_file,
            timeout=10,
            allow_agent=False,
            look_for_keys=o.key_file is None,
        )
        with _known_hosts_lock:
            client.load_host_keys(str(known_hosts))  # keep what other sources added meanwhile
            client.save_host_keys(str(known_hosts))
    except BaseException:
        client.close()  # a refused login leaves the connection open as well
        raise

    def run(command: str) -> str:
        _, stdout, _ = client.exec_command(command, timeout=30)
        return stdout.read().decode("utf-8", errors="replace")

    run.close = client.close
    return run


def parse_facts(output: str) -> dict[str, Any]:
    # Each command's output ends with a marker line; empty outputs keep their slot.
    parts = (
        [p.strip("\n") for p in re.split(r"^@@LABDEX@@$", output, flags=re.MULTILINE)] + [""] * 9
    )[:9]
    hostname, os_release, kernel, units, ports, ports_with_procs, packages = parts[:7]
    cpus, meminfo = parts[7], parts[8]
    os_info = dict(line.split("=", 1) for line in os_release.splitlines() if "=" in line)
    return {
        "hostname": hostname.strip(),
        "os": os_info.get("PRETTY_NAME", "").strip('"') or None,
        "kernel": kernel.strip() or None,
        "units": [line.split()[0] for line in units.splitlines() if line.strip()],
        "ports": parse_ss(ports_with_procs) or parse_ss(ports),
        "packages": sorted(p for p in packages.split() if p),
        "cpus": parse_cpus(cpus),
        "memory_bytes": parse_memory_bytes(meminfo),
    }


def parse_cpus(output: str) -> int | None:
    """`nproc` output -> number of cores, or None when it is not a usable count."""
    try:
        value = int(output.strip())
    except ValueError:
        return None
    return value if value > 0 else None


def parse_memory_bytes(output: str) -> int | None:
    """The `MemTotal:` line of /proc/meminfo -> bytes, or None when it is not usable."""
    match = re.fullmatch(r"MemTotal:\s*([0-9]+)\s*kB", output.strip())
    if match is None:
        return None
    value = int(match.group(1))
    return value * 1024 if value > 0 else None


def pid_units_script(pids: list[int]) -> str:
    """Prints `pid unit` for each pid. /proc/<pid>/cgroup is readable without root."""
    ids = " ".join(str(int(p)) for p in pids)
    return (
        f"for p in {ids}; do "
        "printf '%s %s\\n' \"$p\" \"$(grep -o '[^/]*\\.service' /proc/$p/cgroup 2>/dev/null"
        ' | tail -n 1)"; done'
    )


def parse_pid_units(output: str) -> dict[int, str]:
    units = {}
    for line in output.splitlines():
        cols = line.split()
        if len(cols) == 2 and cols[0].isdigit():
            units[int(cols[0])] = cols[1]
    return units


SS_PROC = re.compile(r'\("([^"]+)",pid=(\d+)')


def parse_ss(output: str) -> list[dict[str, Any]]:
    """`ss -tlnH[p]` lines -> [{"address", "port", "process", "pid"}]. Process only if visible."""
    ports = []
    for line in output.splitlines():
        cols = line.split()
        if len(cols) < 4:
            continue
        local = cols[3]
        address, _, port = local.rpartition(":")
        proc = SS_PROC.search(line)
        ports.append(
            {
                "address": address.strip("[]"),
                "port": int(port) if port.isdigit() else port,
                "process": proc.group(1) if proc else None,
                "pid": int(proc.group(2)) if proc else None,
            }
        )
    return sorted(ports, key=lambda p: (str(p["port"]), p["address"]))


def parse_show(output: str) -> dict[str, dict[str, str]]:
    """`systemctl show a b` prints one block of Key=Value per unit, separated by blank lines."""
    units = {}
    for block in output.strip().split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if "Id" in props:
            units[props["Id"]] = props
    return units


def parse_cat(output: str) -> dict[str, list[dict[str, str]]]:
    """`systemctl cat` prints each file as '# /path' followed by its content, drop-ins included.

    Returns unit name -> [{"path", "content"}] with secrets masked.
    """
    files: dict[str, list[dict[str, str]]] = {}
    current: dict[str, str] | None = None
    unit = None
    for line in output.splitlines():
        if line.startswith("# /") and (".service" in line):
            path = line[2:].strip()
            name = Path(path).name
            if path.endswith(".conf"):  # drop-in: /etc/systemd/system/x.service.d/override.conf
                name = Path(path).parent.name.removesuffix(".d")
            unit = name
            current = {"path": path, "content": ""}
            files.setdefault(unit, []).append(current)
        elif current is not None:
            current["content"] += mask_unit_line(line) + "\n"
    for entries in files.values():
        for f in entries:
            f["content"] = f["content"].strip() + "\n"
    return files


def mask_unit_line(line: str) -> str:
    """Mask secrets in one line of a unit file: `Environment=` values of secret-looking names,
    and secret options and URL credentials in every line (`ExecStart=... --db-password=x`)."""
    if not line.startswith("Environment="):
        return mask_text(line)
    try:
        assignments = shlex.split(line[len("Environment=") :], posix=True)
    except ValueError:  # unbalanced quotes: mask what we can as text
        return mask_text(line)
    masked = []
    for a in assignments:
        key, sep, value = a.partition("=")
        if sep and value:
            masked.append(f"{key}={MASK}" if is_secret_name(key) else f"{key}={mask_text(value)}")
        else:
            masked.append(a)
    return "Environment=" + " ".join(f'"{m}"' if re.search(r"\s", m) else m for m in masked)


def _exec_start(value: str) -> str | None:
    """systemd shows ExecStart as '{ path=/usr/bin/x ; argv[]=/usr/bin/x --flag ; ... }'."""
    m = re.search(r"argv\[\]=([^;]*)", value or "")
    return m.group(1).strip() if m else (value or None)


def build_result(
    source: SourceConfig,
    facts: dict[str, Any],
    details: dict[str, dict[str, str]],
    files: dict[str, list[dict[str, str]]],
) -> CollectResult:
    o = parse(LinuxOptions, source)
    hostname = facts["hostname"] or source.name
    host = CollectedEntity(
        kind="linux_host",
        external_id=hostname,
        name=hostname,
        attributes={
            "address": o.address or o.host,
            "os": facts["os"],
            "kernel": facts["kernel"],
            "listening_ports": [{k: v for k, v in p.items() if k != "pid"} for p in facts["ports"]],
            "manual_packages": facts["packages"],
        },
    )
    if facts["cpus"] is not None:
        host.attributes["cpus"] = facts["cpus"]
    if facts["memory_bytes"] is not None:
        host.attributes["memory_bytes"] = facts["memory_bytes"]
    result = CollectResult(entities=[host])
    include_all = o.include_all_services
    for unit in facts["units"]:
        d = details.get(unit, {})
        fragment = d.get("FragmentPath") or ""
        pid = int(d.get("MainPID", "0")) if d.get("MainPID", "0").isdigit() else 0
        # A port belongs to the unit if its process is the main process or runs in the unit's
        # cgroup, e.g. node started by `yarn start` as a child of the main process.
        pid_units = facts.get("pid_units", {})
        ports = sorted(
            {
                f"{p['address']}:{p['port']}"
                for p in facts["ports"]
                if p["pid"] and (p["pid"] == pid or pid_units.get(p["pid"]) == unit)
            }
        )
        origin = "package" if fragment.startswith(PACKAGE_DIRS) else "custom"
        # A Debian box runs ~20 package services (cron, journald, ...). Keep the ones the user
        # wrote or that serve something on the network, unless asked for everything.
        if origin == "package" and not ports and not include_all:
            continue
        service = CollectedEntity(
            kind="service",
            external_id=f"{hostname}/{unit}",
            name=unit.removesuffix(".service"),
            attributes={
                "unit": {
                    "name": unit,
                    "description": d.get("Description"),
                    "origin": origin,
                    "enabled": d.get("UnitFileState"),
                    "restart": d.get("Restart"),
                    "started_at": d.get("ActiveEnterTimestamp") or None,
                },
                "runtime": {
                    "exec_start": mask_text(_exec_start(d.get("ExecStart", "")) or "") or None,
                    "user": d.get("User") or "root",
                    "group": d.get("Group") or None,
                    "working_dir": d.get("WorkingDirectory") or None,
                    "environment_files": d.get("EnvironmentFiles") or None,
                    "ports": ports,
                },
                "files": files.get(unit, []),
            },
        )
        result.entities.append(service)
        result.relations.append(CollectedRelation(service.key, host.key, "runs_on"))
    return result
