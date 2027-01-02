"""Rebuild runbook per host: "if this machine dies tomorrow, here is how to rebuild it".

A host is a Proxmox guest (VM or LXC), or a Docker or Linux host that does not run on one.
Everything that runs on it (transitively, via `runs_on`) belongs to its runbook. The runbook is
derived from the latest finished scan; only the state of its open tasks is stored.

For the export, the last runbook of each host whose sources were all read is kept as a
`RunbookSnapshot`. When a later scan misses one of those sources, the export uses the kept
runbook instead of a gappy one (see `export_runbooks`).
"""

from __future__ import annotations

import hashlib
import re
import shlex
from collections import defaultdict
from datetime import UTC, datetime
from functools import cache
from pathlib import PurePosixPath
from typing import Any

from sqlmodel import Session, select

from app.core.analysis import databases, dns_server
from app.core.analysis.backups import restore_plan
from app.core.analysis.guest import create_command, guest_needs, has_active_backup, keep_needs
from app.core.analysis.inventory import GUEST_KINDS, Inventory
from app.core.analysis.notes import RunbookNotes
from app.core.analysis.source_results import failed_sources
from app.kinds import Kind, Rel
from app.masking import MASK, mask_text
from app.models import Entity, RunbookSnapshot, RunbookTask, Scan

# Bind sources that are part of the OS or Docker itself, not user data.
SYSTEM_DIRS = ("/var/run", "/run", "/proc", "/sys", "/dev")
SYSTEM_FILES = ("/etc/localtime", "/etc/timezone")
# Program folders managed by the OS package manager; /usr/local and /opt are not.
PACKAGE_DIRS = ("/usr", "/bin", "/sbin", "/lib", "/lib64")
_MASKED_VAR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=" + re.escape(MASK))


def _start_order(inv: Inventory, projects: list[Entity]) -> list[Entity]:
    """Compose projects whose containers others depend on come first; otherwise by name."""
    members = {p.id: set(inv.sources(p.id, "member_of")) for p in projects}
    project_of = {c: p for p, cs in members.items() for c in cs}
    needs: dict[int, set[int]] = {p.id: set() for p in projects}
    for p in projects:
        for c in members[p.id]:
            for dep in inv.targets(c, "depends_on"):
                if project_of.get(dep, p.id) != p.id:
                    needs[p.id].add(project_of[dep])
    ordered: list[Entity] = []
    remaining = sorted(projects, key=lambda p: p.name.lower())
    while remaining:
        ready = [p for p in remaining if needs[p.id] <= {o.id for o in ordered}] or remaining[:1]
        ordered.append(ready[0])
        remaining.remove(ready[0])
    return ordered


def _under(path: str, folders: tuple[str, ...]) -> bool:
    return any(path == f or path.startswith(f + "/") for f in folders)


def _is_data_path(source: str) -> bool:
    return not (source in SYSTEM_FILES or _under(source, SYSTEM_DIRS))


def _is_package_dir(folder: str) -> bool:
    return _under(folder, PACKAGE_DIRS) and not _under(folder, ("/usr/local",))


def _masked_files(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mask secrets in file contents again: older scans and command lines were not masked."""
    return [{**f, "content": mask_text(f["content"])} if f.get("content") else f for f in files]


def compose_command(step: dict[str, Any]) -> str:
    """Start the project exactly as recorded: same folder, project name and file order."""
    parts = ["docker", "compose", "-p", shlex.quote(step["name"])]
    for f in step["files"]:
        if f.get("path"):
            parts += ["-f", shlex.quote(f["path"])]
    up = " ".join([*parts, "up", "-d"])
    return f"cd {shlex.quote(step['working_dir'])} && {up}" if step.get("working_dir") else up


def service_command(step: dict[str, Any]) -> str:
    return f"systemctl daemon-reload && systemctl enable --now {shlex.quote(step['unit'] or '')}"


def _needed_devices(inv: Inventory, members: set[int]) -> list[dict[str, Any]]:
    """Devices entered by hand that the host needs, nearest first: what it or anything on it is
    connected to, runs on or depends on, also through its Proxmox node or another device (#98).
    A Compose project on the host belongs to it here, as its steps do in the runbook."""
    roots = members.union(*(inv.targets(m, Rel.MEMBER_OF) for m in members))
    seen, queue, devices = set(roots), sorted(roots), []
    for current in queue:  # grows while it is walked: breadth first
        for rel in (Rel.RUNS_ON, Rel.CONNECTED_TO, Rel.DEPENDS_ON):
            for target in inv.targets(current, rel):
                if target in seen:
                    continue
                seen.add(target)
                queue.append(target)
                if inv.entities[target].kind == Kind.DEVICE:
                    devices.append(
                        {
                            "name": inv.entities[target].name,
                            **inv.attrs(target),
                            "needed_by": inv.entities[current].name,
                        }
                    )
    return devices


def _affected(inv: Inventory, host_id: int) -> list[dict[str, Any]]:
    """Everything that is down while the host is rebuilt (#87)."""
    return [
        {
            "id": d["id"],
            "name": inv.entities[d["id"]].name,
            "kind": inv.entities[d["id"]].kind,
            "depth": d["depth"],
        }
        for d in inv.dependents(host_id)
    ]


def _task(key: str, kind: str, text: str, **params: Any) -> dict[str, Any]:
    """`text` is the English wording for the Markdown export; the UI translates `kind`."""
    return {"key": key, "kind": kind, "params": params, "text": text, "custom": False}


def _secret_task(entity: Entity, var: str) -> dict[str, Any]:
    return _task(
        f"secret:{entity.id}:{var}",
        "secret",
        f"Store {var} of {entity.name} in your password manager; Labdex does not keep it.",
        var=var,
        container=entity.name,
    )


def _custom_tasks(stored: list[RunbookTask]) -> list[dict[str, Any]]:
    """The tasks the user added, in the order they were added."""
    return [
        {
            "key": t.key,
            "kind": "custom",
            "params": {},
            "text": t.text or "",
            "custom": True,
            "done": t.done,
        }
        for t in sorted(stored, key=lambda t: t.id or 0)
        if t.key.startswith("custom:")
    ]


def _machine(
    inv: Inventory, host: Entity, node: Entity | None, reporters: list[Entity]
) -> dict[str, Any]:
    """The guest's own settings plus what its Docker or Linux host (`reporters`) said."""
    machine: dict[str, Any] = {"kind": host.kind, "name": host.name}
    if node is not None:
        machine["node"] = node.name
    for e in [host, *reporters]:
        attrs = dict(inv.attrs(e.id))
        # The Docker collector reports cpus/memory_bytes; guests report cores/memory_mb.
        if attrs.get("cpus") and not attrs.get("cores"):
            attrs["cores"] = attrs["cpus"]
        if attrs.get("memory_bytes") and not attrs.get("memory_mb"):
            attrs["memory_mb"] = round(attrs["memory_bytes"] / 2**20)
        for key in ("cores", "memory_mb", "ips", "address", "os", "kernel", "docker_version"):
            value = attrs.get(key)
            if value not in (None, "", []) and key not in machine:
                machine[key] = value
    return machine


def _backup_list(inv: Inventory, containers: list[Entity]) -> list[dict[str, Any]]:
    """Bind mounts and named volumes that hold data."""
    backup: list[dict[str, Any]] = []
    for c in containers:
        storage = inv.attrs(c.id).get("storage") or {}
        for b in storage.get("binds") or []:
            if b.get("source") and _is_data_path(b["source"]):
                backup.append(
                    {
                        "container": c.name,
                        "type": "bind",
                        "source": b["source"],
                        "target": b.get("target"),
                        "read_only": bool(b.get("read_only")),
                    }
                )
        for v in storage.get("volumes") or []:
            backup.append(
                {
                    "container": c.name,
                    "type": "volume",
                    "source": v.get("name"),
                    "target": v.get("target"),
                    "read_only": bool(v.get("read_only")),
                }
            )
    return backup


def _service_steps(
    inv: Inventory, services: list[Entity]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Steps and tasks for the host's own systemd services; packages bring theirs along."""
    steps: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    for s in services:
        a = inv.attrs(s.id)
        if (a.get("unit") or {}).get("origin") == "package":
            continue
        step = {
            "type": "service",
            "id": s.id,
            "name": s.name,
            "unit": (a.get("unit") or {}).get("name"),
            "files": _masked_files(a.get("files") or []),
        }
        step["command"] = service_command(step)
        steps.append(step)
        if not any((f.get("content") or "").strip() for f in step["files"]):
            tasks.append(
                _task(
                    f"unit_file:{s.id}",
                    "unit_file",
                    f"Keep a copy of {step['unit'] or s.name}; Labdex could not read the unit "
                    "file.",
                    unit=step["unit"] or s.name,
                )
            )
        for f in step["files"]:
            masked = sorted(set(_MASKED_VAR.findall(f.get("content") or "")))
            tasks += [_secret_task(s, var) for var in masked]
        # The unit file alone is not enough: the program it starts lives somewhere else.
        runtime = a.get("runtime") or {}
        folder = runtime.get("working_dir") or str(
            PurePosixPath((runtime.get("exec_start") or "").split(" ")[0]).parent
        )
        if folder and folder != "." and not _is_package_dir(folder):
            tasks.append(
                _task(
                    f"service_files:{s.id}",
                    "service_files",
                    f"Back up {folder}: {s.name} runs from there and it is not part of a package.",
                    path=folder,
                    service=s.name,
                )
            )
    return steps, tasks


def _compose_steps(
    inv: Inventory, ids: set[int]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Steps and tasks for the Compose projects with a container on the host, in start order."""
    steps: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    projects = [
        p for p in inv.by_kind["compose_project"] if set(inv.sources(p.id, "member_of")) & ids
    ]
    for p in _start_order(inv, projects):
        a = inv.attrs(p.id)
        files = _masked_files(a.get("files") or [])
        step = {
            "type": "compose",
            "id": p.id,
            "name": p.name,
            "working_dir": a.get("working_dir"),
            "files": files,
            "containers": sorted(inv.entities[c].name for c in inv.sources(p.id, "member_of")),
        }
        step["command"] = compose_command(step)
        steps.append(step)
        tasks += [
            _task(
                f"compose_file:{p.id}:{f.get('path')}",
                "compose_file",
                f"Keep a copy of {f.get('path')} (Compose project {p.name}); Labdex could "
                f"not read it ({f.get('error') or 'no file'}).",
                path=f.get("path"),
                project=p.name,
            )
            for f in files
            if not f.get("content")
        ]
    return steps, tasks


def _container_tasks(inv: Inventory, containers: list[Entity]) -> list[dict[str, Any]]:
    """Containers outside Compose have to be recreated by hand; secrets are never stored."""
    by_hand = [
        _task(
            f"container:{c.id}",
            "container",
            f"Write down how container {c.name} is started; it is not part of a Compose project.",
            container=c.name,
        )
        for c in containers
        if not (inv.attrs(c.id).get("compose") or {}).get("project")
    ]
    secrets = [
        _secret_task(c, var)
        for c in containers
        for var, value in sorted(((inv.attrs(c.id).get("config") or {}).get("env") or {}).items())
        if value == MASK
    ]
    return by_hand + secrets


def _databases(inv: Inventory, containers: list[Entity]) -> list[dict[str, Any]]:
    dumps = []
    for c in containers:
        a = inv.attrs(c.id)
        if kind := databases.engine((a.get("image") or {}).get("reference") or ""):
            env = (a.get("config") or {}).get("env") or {}
            dumps.append(databases.commands(kind, c.name, env))
    return dumps


def _guest(
    inv: Inventory, host: Entity, node: Entity | None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """How to recreate the VM or LXC itself (#56 feedback), and the tasks for it."""
    a = inv.attrs(host.id)
    details = a.get("guest")
    if host.kind not in GUEST_KINDS or not details:
        return None, []
    vmid = str(a.get("vmid") or host.external_id)
    guest = {
        **details,
        "vmid": vmid,
        "command": create_command(host.kind, vmid, details),
        "backup_jobs": a.get("backup_jobs"),  # None: could not be read
        "snapshots": a.get("snapshots") or [],
        "pbs": None,  # no Proxmox Backup Server in this scan
        "needs": guest_needs(details, inv.attrs(node.id) if node is not None else {}),
    }
    tasks: list[dict[str, Any]] = []
    backups = (inv.backups or {}).get(host.id)
    if backups is not None:
        restore = restore_plan(host.kind, vmid, backups, details.get("disks") or [])
        guest["pbs"] = {
            "backups": backups.rows,
            "incomplete": backups.incomplete,
            "restore": restore,
        }
        if restore and restore["encrypted"]:
            tasks.append(
                _task(
                    "backup_key",
                    "backup_key",
                    "The backups of this guest are encrypted: keep a copy of the encryption "
                    "key outside Proxmox. Without it they cannot be restored.",
                )
            )
    if host.kind == "lxc":
        tasks.append(
            _task(
                "lxc_template",
                "lxc_template",
                "Note which template this LXC was created from (for example "
                "debian-12-standard); Proxmox does not keep it.",
            )
        )
    tasks += [
        _task(
            f"passthrough:{key}:{value}",
            "passthrough",
            f"Check that the device passed through as {key} ({value}) exists on the "
            "node you rebuild on.",
            device=key,
            value=value,
        )
        for key, value in details.get("passthrough", {}).items()
    ]
    started = _aware(inv.scan.started_at) if inv.scan else datetime.now(UTC)
    backed_up = backups is not None and backups.is_recent(started)
    if has_active_backup(guest["backup_jobs"]) is not True and not backed_up:
        tasks.append(
            _task(
                "proxmox_backup",
                "proxmox_backup",
                "No enabled Proxmox backup job is known to include this guest. Add one, "
                "or note how it is backed up.",
            )
        )
    return guest, tasks


def _routes(inv: Inventory, ids: set[int]) -> list[dict[str, Any]]:
    """The domains a reverse proxy sends to the host or to something on it."""
    routes = []
    for d in inv.by_kind["domain"]:
        for target in inv.targets(d.id, "routes_to"):
            if target in ids:
                proxy = inv.attrs(d.id).get("proxy") or {}
                routes.append(
                    {
                        "domain": d.name,
                        "target": inv.entities[target].name,
                        "proxy": proxy.get("type"),
                        "upstreams": [u.get("url") for u in proxy.get("upstreams") or []],
                    }
                )
    return sorted(routes, key=lambda r: r["domain"])


def _general_tasks(backup: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tasks = [
        _task(
            "network",
            "network",
            "Router and firewall: DHCP reservation or static IP, port forwards, "
            "DNS records and firewall rules for this host.",
        )
    ]
    if backup:
        # The key changes with the list, so a new bind mount or volume reopens the task.
        listed = "\n".join(sorted(f"{b['type']}:{b['source']}" for b in backup))
        tasks.append(
            _task(
                f"backup:{hashlib.sha256(listed.encode()).hexdigest()[:12]}",
                "backup",
                "Check that every path in the backup list is in a working backup.",
            )
        )
    return tasks


def build_runbook(inv: Inventory, host: Entity, stored: list[RunbookTask]) -> dict[str, Any]:
    entities = inv.subtree(host.id)
    ids = {e.id for e in entities}
    by_kind: dict[str, list[Entity]] = defaultdict(list)
    for e in sorted(entities, key=lambda e: e.name.lower()):
        by_kind[e.kind].append(e)
    containers = by_kind["container"]
    on = (inv.entities[t] for t in inv.targets(host.id, "runs_on"))
    node = next((e for e in on if e.kind == "node"), None)

    backup = _backup_list(inv, containers)
    # Own systemd services first (often DNS or storage), then Compose.
    services, service_tasks = _service_steps(inv, by_kind["service"])
    projects, project_tasks = _compose_steps(inv, ids)
    guest, guest_tasks = _guest(inv, host, node)
    generated = [
        *service_tasks,
        *project_tasks,
        *_container_tasks(inv, containers),
        *guest_tasks,
        *_general_tasks(backup),
    ]
    done = {t.key: bool(t.done) for t in stored}

    return {
        "host": {"id": host.id, "name": host.name, "kind": host.kind},
        "scan_id": inv.scan.id if inv.scan else None,
        # A partial scan can leave out services: say so instead of looking complete.
        "incomplete": bool(inv.scan and inv.scan.status != "ok"),
        "scan_errors": list(inv.scan.errors or []) if inv.scan else [],
        "machine": _machine(inv, host, node, [*by_kind["docker_host"], *by_kind["linux_host"]]),
        "guest": guest,
        "packages": sorted(
            {p for e in by_kind["linux_host"] for p in inv.attrs(e.id).get("manual_packages") or []}
        ),
        "steps": services + projects,
        "dns_servers": [
            {"id": d.id, "name": d.name, **dns_server.restore_plan(inv.attrs(d.id))}
            for d in by_kind["dns_server"]
        ],
        "devices": _needed_devices(inv, ids),
        "backup": backup,
        "databases": _databases(inv, containers),
        "routes": _routes(inv, ids),
        "tasks": [
            *({**t, "done": done.get(t["key"], False)} for t in generated),
            *_custom_tasks(stored),
        ],
        "impact": _affected(inv, host.id),
        "place": inv.places[host.id],  # for the order over all hosts, see rebuild_order.py
    }


# Which gap of the overview an open task counts as (#229); the rest is "other".
GAPS = {
    "compose_file": "files",
    "unit_file": "files",
    "proxmox_backup": "backup",
    "secret": "secrets",
}


def summary(book: dict[str, Any]) -> dict[str, Any]:
    """The host in the list of runbooks: what is still missing to rebuild it."""
    gaps = {"files": 0, "backup": 0, "secrets": 0, "other": 0}
    for task in book["tasks"]:
        if not task["done"]:
            gaps[GAPS.get(task["kind"], "other")] += 1
    return {
        **book["host"],
        "open_tasks": sum(gaps.values()),
        "gaps": gaps,
        "steps": len(book["steps"]),
        "incomplete": book["incomplete"],
        "kept": bool(book.get("kept_from")),
    }


def stored_tasks(session: Session, host_id: int) -> list[RunbookTask]:
    return list(session.exec(select(RunbookTask).where(RunbookTask.host_id == host_id)))


def all_runbooks(session: Session) -> list[dict[str, Any]]:
    inv = Inventory(session)
    return [build_runbook(inv, h, stored_tasks(session, h.id)) for h in inv.hosts()]


def host_sources(inv: Inventory, host_id: int) -> list[str]:
    """The sources that contribute to a host's runbook: everything that runs on it, the domains
    that route to it and, for a guest, every backup server: also one without a backup of it, as
    "no backup" is only known while that server can be read."""
    members = {e.id for e in inv.subtree(host_id)}
    # Devices entered by hand come from no source.
    sources = {inv.entities[i].source for i in members if inv.entities[i].kind != Kind.DEVICE}
    for d in inv.by_kind["domain"]:
        if members.intersection(inv.targets(d.id, "routes_to")):
            sources.add(d.source)
    if inv.entities[host_id].kind in GUEST_KINDS:
        sources.update(e.source for e in inv.by_kind["backup_store"])
    return sorted(sources)


def _refresh_tasks(book: dict[str, Any], stored: list[RunbookTask]) -> list[dict[str, Any]]:
    """Generated tasks from the kept runbook with their current state, plus today's own tasks."""
    done = {t.key: t.done for t in stored}
    generated = [
        {**t, "done": done.get(t["key"], t["done"])} for t in book["tasks"] if not t["custom"]
    ]
    return generated + _custom_tasks(stored)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def export_runbooks(session: Session, max_age_days: int = 14) -> list[dict[str, Any]]:
    """Runbooks for the export. A host whose sources were all read in the latest scan gets a
    fresh runbook. A host that depends on a source the scan missed gets its kept runbook
    instead, marked with `kept_from` (and `stale` once it is older than `max_age_days`);
    without a kept one it gets the fresh one with its warning.

    Only reads: the kept runbooks are updated once per scan by `refresh_runbook_snapshots`."""
    return _runbooks(session, max_age_days, write=False)


def kept_runbooks(
    session: Session, inv: Inventory, max_age_days: int = 14
) -> tuple[list[dict[str, Any]], dict[int, int]]:
    """The kept runbooks of hosts that are missing in the latest scan because their source could
    not be read. That is often the moment they are needed: the host is down.

    Also which hosts they cover, as host id -> id of the missing guest: a Docker or Linux host
    that ran on it now looks like a host of its own, but is the same machine."""
    if inv.scan is None or inv.scan.status == "ok":
        return [], {}
    present = {h.id for h in inv.hosts()}
    books = export_runbooks(session, max_age_days)
    kept = [b for b in books if b.get("kept_from") and b["host"]["id"] not in present]
    members = {s.host_id: s.members or [] for s in session.exec(select(RunbookSnapshot))}
    missing = [b["host"]["id"] for b in kept]
    return kept, {m: guest for guest in missing for m in members[guest] if m in present}


def refresh_runbook_snapshots(session: Session) -> None:
    """After a scan: keep the runbook of every host whose sources were all read as the one to
    fall back to, and drop those of hosts a complete scan no longer saw (#48, #129)."""
    _runbooks(session, write=True)


def _keep_unreadable(book: dict[str, Any], earlier: dict[str, Any]) -> None:
    """A source can be read while one part of it cannot. Take that part from the kept runbook,
    so it is not lost when this book replaces it."""
    if book["guest"]:
        keep_needs(book["guest"]["needs"], (earlier.get("guest") or {}).get("needs") or {})
    plans = {plan["id"]: plan for plan in earlier.get("dns_servers") or []}
    for plan in book["dns_servers"]:
        dns_server.keep_plan(plan, plans.get(plan["id"]) or {})


def _runbooks(session: Session, max_age_days: int = 14, *, write: bool) -> list[dict[str, Any]]:
    inv = Inventory(session)
    if inv.scan is None:
        return []
    failed = failed_sources(session, inv.scan)
    kept = {s.host_id: s for s in session.exec(select(RunbookSnapshot))}
    now = datetime.now(UTC)
    books: list[dict[str, Any]] = []
    present: set[int] = set()

    @cache
    def as_of(scan_id: int) -> Inventory | None:
        scan = session.get(Scan, scan_id)
        return Inventory(session, scan) if scan else None

    def use_kept(snap: RunbookSnapshot) -> None:
        book = dict(snap.book)
        book["tasks"] = _refresh_tasks(book, stored_tasks(session, snap.host_id))
        # Devices are entered by hand and change without a scan: today's ones, connected to what
        # that scan saw.
        then = as_of(snap.scan_id)
        if then and snap.host_id in then.entities:
            members = {e.id for e in then.subtree(snap.host_id)}
            book["devices"] = _needed_devices(then, members)
            book["impact"] = _affected(then, snap.host_id)
        age = now - _aware(snap.scan_started_at)
        book["incomplete"] = False
        book["kept_from"] = {
            "scan_id": snap.scan_id,
            "started_at": _aware(snap.scan_started_at).isoformat(),
            "failed": sorted(failed & set(snap.sources)),
            "stale": age.days >= max_age_days,
        }
        books.append(book)

    hosts = inv.hosts()
    host_ids = {h.id for h in hosts}
    # A guest whose source failed is gone from this scan, and a Docker or Linux host that ran
    # on it now looks like a host of its own. Its kept runbook already covers that machine.
    covered: set[int] = set()
    for host_id, snap in kept.items():
        if host_id not in host_ids and failed & set(snap.sources):
            covered.update(m for m in (snap.members or []) if m != host_id)

    for host in hosts:
        if host.id in covered:
            continue
        present.add(host.id)
        sources = host_sources(inv, host.id)
        snap = kept.get(host.id)
        missed = failed & (set(sources) | set(snap.sources if snap else []))
        if missed and snap is not None:
            use_kept(snap)
            continue
        book = build_runbook(inv, host, stored_tasks(session, host.id))
        if snap is not None:
            _keep_unreadable(book, snap.book)
        # A source that failed completely leaves nothing behind in this scan, so the host's
        # sources are only known for sure from a complete scan or an earlier kept runbook.
        if not missed and (inv.scan.status == "ok" or snap is not None):
            # Every source of this host was read: the runbook is complete, whatever happened
            # to other hosts' sources, and becomes the one to fall back to.
            book["incomplete"] = False
            if write:
                row = snap or RunbookSnapshot(
                    host_id=host.id, scan_id=inv.scan.id, scan_started_at=inv.scan.started_at
                )
                row.scan_id = inv.scan.id
                row.scan_started_at = inv.scan.started_at
                row.sources = sources
                row.members = sorted(e.id for e in inv.subtree(host.id))
                row.book = book
                session.add(row)
        books.append(book)

    for host_id, snap in kept.items():
        if host_id in present:
            continue
        if failed & set(snap.sources):
            # The host is missing because its source could not be read, not because it is gone.
            use_kept(snap)
        elif inv.scan.status == "ok" and write:
            session.delete(snap)  # gone in a complete scan: it was removed
    # Onto copies, after the kept runbooks: notes are not part of what a scan saw.
    notes = RunbookNotes(session, inv)
    books = [
        notes.add(b, kept[b["host"]["id"]].members if b.get("kept_from") else None) for b in books
    ]
    if write:
        session.commit()
    return sorted(books, key=lambda b: (b["host"]["name"].lower(), b["host"]["kind"]))
