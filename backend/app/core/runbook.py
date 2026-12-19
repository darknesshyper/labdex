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
from pathlib import PurePosixPath
from typing import Any

from sqlmodel import Session, select

from app.core.guest import create_command, has_active_backup
from app.core.impact import dependents
from app.core.masking import MASK, mask_text
from app.models import Entity, EntitySnapshot, Relation, RunbookSnapshot, RunbookTask, Scan

GUEST_KINDS = ("vm", "lxc")
HOST_KINDS = (*GUEST_KINDS, "docker_host", "linux_host")
# Bind sources that are part of the OS or Docker itself, not user data.
SYSTEM_DIRS = ("/var/run", "/run", "/proc", "/sys", "/dev")
SYSTEM_FILES = ("/etc/localtime", "/etc/timezone")
# Program folders managed by the OS package manager; /usr/local and /opt are not.
PACKAGE_DIRS = ("/usr", "/bin", "/sbin", "/lib", "/lib64")
_MASKED_VAR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=" + re.escape(MASK))


class Inventory:
    """The latest finished scan, indexed for runbook building."""

    def __init__(self, session: Session):
        self.scan = session.exec(
            select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
        ).first()
        scan_id = self.scan.id if self.scan else -1
        # Membership by snapshot: `last_seen_scan` can point to a scan that finished later.
        in_scan = select(EntitySnapshot.entity_id).where(EntitySnapshot.scan_id == scan_id)
        self.entities = {
            e.id: e for e in session.exec(select(Entity).where(Entity.id.in_(in_scan)))
        }
        self.attributes: dict[int, dict[str, Any]] = {
            s.entity_id: s.attributes
            for s in session.exec(select(EntitySnapshot).where(EntitySnapshot.scan_id == scan_id))
        }
        self.out: dict[int, list[tuple[str, int]]] = defaultdict(list)
        self.into: dict[int, list[tuple[str, int]]] = defaultdict(list)
        for r in session.exec(select(Relation).where(Relation.scan_id == scan_id)):
            if r.from_id in self.entities and r.to_id in self.entities:
                self.out[r.from_id].append((r.type, r.to_id))
                self.into[r.to_id].append((r.type, r.from_id))

    def attrs(self, entity_id: int) -> dict[str, Any]:
        return self.attributes.get(entity_id) or {}

    def targets(self, entity_id: int, rel: str) -> list[int]:
        return [t for r, t in self.out[entity_id] if r == rel]

    def sources(self, entity_id: int, rel: str) -> list[int]:
        return [s for r, s in self.into[entity_id] if r == rel]

    def hosts(self) -> list[Entity]:
        """Guests, plus Docker and Linux hosts that do not run on a known guest."""

        def on_guest(entity_id: int) -> bool:
            # Follow runs_on all the way up: Docker -> Linux host -> VM is still on the VM.
            seen, stack = {entity_id}, [entity_id]
            while stack:
                for t in self.targets(stack.pop(), "runs_on"):
                    if self.entities[t].kind in GUEST_KINDS:
                        return True
                    if t not in seen:
                        seen.add(t)
                        stack.append(t)
            return False

        def is_host(e: Entity) -> bool:
            if e.kind in GUEST_KINDS:
                return True
            return e.kind in HOST_KINDS and not on_guest(e.id)

        hosts = [e for e in self.entities.values() if is_host(e)]
        return sorted(hosts, key=lambda e: (e.name.lower(), e.kind))

    def subtree(self, host_id: int) -> list[Entity]:
        """Everything that runs on the host, directly or through a Docker or Linux host."""
        seen, stack = {host_id}, [host_id]
        while stack:
            for child in self.sources(stack.pop(), "runs_on"):
                if child not in seen:
                    seen.add(child)
                    stack.append(child)
        return [self.entities[i] for i in seen]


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


def build_runbook(inv: Inventory, host: Entity, stored: list[RunbookTask]) -> dict[str, Any]:
    entities = inv.subtree(host.id)
    by_kind: dict[str, list[Entity]] = defaultdict(list)
    for e in sorted(entities, key=lambda e: e.name.lower()):
        by_kind[e.kind].append(e)
    ids = {e.id for e in entities}

    # Machine: the guest's own settings plus what its Docker/Linux host reported.
    machine: dict[str, Any] = {"kind": host.kind, "name": host.name}
    node = next(iter(inv.targets(host.id, "runs_on")), None)
    if node is not None and inv.entities[node].kind == "node":
        machine["node"] = inv.entities[node].name
    for e in [host, *by_kind["docker_host"], *by_kind["linux_host"]]:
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
    packages = sorted(
        {p for e in by_kind["linux_host"] for p in inv.attrs(e.id).get("manual_packages") or []}
    )

    tasks: list[dict[str, Any]] = []

    def task(key: str, kind: str, text: str, **params: Any) -> None:
        """`text` is the English wording for the Markdown export; the UI translates `kind`."""
        tasks.append({"key": key, "kind": kind, "params": params, "text": text, "custom": False})

    # Backup list: bind mounts and named volumes that hold data.
    backup: list[dict[str, Any]] = []
    for c in by_kind["container"]:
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

    # Steps in start order: own systemd services first (often DNS or storage), then Compose.
    steps: list[dict[str, Any]] = []
    for s in by_kind["service"]:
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
        for f in step["files"]:
            for var in sorted(set(_MASKED_VAR.findall(f.get("content") or ""))):
                task(
                    f"secret:{s.id}:{var}",
                    "secret",
                    f"Store {var} of {s.name} in your password manager; Labdex does not keep it.",
                    var=var,
                    container=s.name,
                )
        # The unit file alone is not enough: the program it starts lives somewhere else.
        runtime = a.get("runtime") or {}
        folder = runtime.get("working_dir") or str(
            PurePosixPath((runtime.get("exec_start") or "").split(" ")[0]).parent
        )
        if folder and folder != "." and not _is_package_dir(folder):
            task(
                f"service_files:{s.id}",
                "service_files",
                f"Back up {folder}: {s.name} runs from there and it is not part of a package.",
                path=folder,
                service=s.name,
            )
    projects = [
        p
        for p in inv.entities.values()
        if p.kind == "compose_project" and set(inv.sources(p.id, "member_of")) & ids
    ]
    for p in _start_order(inv, projects):
        a = inv.attrs(p.id)
        files = _masked_files(a.get("files") or [])
        containers = sorted(inv.entities[c].name for c in inv.sources(p.id, "member_of"))
        step = {
            "type": "compose",
            "id": p.id,
            "name": p.name,
            "working_dir": a.get("working_dir"),
            "files": files,
            "containers": containers,
        }
        step["command"] = compose_command(step)
        steps.append(step)
        for f in files:
            if not f.get("content"):
                task(
                    f"compose_file:{p.id}:{f.get('path')}",
                    "compose_file",
                    f"Keep a copy of {f.get('path')} (Compose project {p.name}); Labdex could "
                    f"not read it ({f.get('error') or 'no file'}).",
                    path=f.get("path"),
                    project=p.name,
                )
    # Containers outside Compose have to be recreated by hand.
    for c in by_kind["container"]:
        if not (inv.attrs(c.id).get("compose") or {}).get("project"):
            task(
                f"container:{c.id}",
                "container",
                f"Write down how container {c.name} is started; it is not part of a Compose "
                "project.",
                container=c.name,
            )

    # Secrets: values Labdex never stores.
    for c in by_kind["container"]:
        env = (inv.attrs(c.id).get("config") or {}).get("env") or {}
        for var, value in sorted(env.items()):
            if value == MASK:
                task(
                    f"secret:{c.id}:{var}",
                    "secret",
                    f"Store {var} of {c.name} in your password manager; Labdex does not keep it.",
                    var=var,
                    container=c.name,
                )

    # Proxmox guest: how to recreate the VM or LXC itself (#56 feedback).
    guest: dict[str, Any] | None = None
    if host.kind in GUEST_KINDS:
        a = inv.attrs(host.id)
        details = a.get("guest")
        vmid = str(a.get("vmid") or host.external_id)
        if details:
            guest = {
                **details,
                "vmid": vmid,
                "command": create_command(host.kind, vmid, details),
                "backup_jobs": a.get("backup_jobs"),  # None: could not be read
                "snapshots": a.get("snapshots") or [],
            }
            if host.kind == "lxc":
                task(
                    "lxc_template",
                    "lxc_template",
                    "Note which template this LXC was created from (for example "
                    "debian-12-standard); Proxmox does not keep it.",
                )
            for key, value in details.get("passthrough", {}).items():
                task(
                    f"passthrough:{key}:{value}",
                    "passthrough",
                    f"Check that the device passed through as {key} ({value}) exists on the "
                    "node you rebuild on.",
                    device=key,
                    value=value,
                )
            if has_active_backup(guest["backup_jobs"]) is not True:
                task(
                    "proxmox_backup",
                    "proxmox_backup",
                    "No enabled Proxmox backup job is known to include this guest. Add one, "
                    "or note how it is backed up.",
                )

    routes = []
    for d in inv.entities.values():
        if d.kind != "domain":
            continue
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
    routes.sort(key=lambda r: r["domain"])

    task(
        "network",
        "network",
        "Router and firewall: DHCP reservation or static IP, port forwards, "
        "DNS records and firewall rules for this host.",
    )
    if backup:
        # The key changes with the list, so a new bind mount or volume reopens the task.
        listed = "\n".join(sorted(f"{b['type']}:{b['source']}" for b in backup))
        task(
            f"backup:{hashlib.sha256(listed.encode()).hexdigest()[:12]}",
            "backup",
            "Check that every path in the backup list is in a working backup.",
        )

    state = {t.key: t for t in stored}
    for t in tasks:
        row = state.get(t["key"])
        t["done"] = bool(row and row.done)
    tasks += [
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

    return {
        "host": {"id": host.id, "name": host.name, "kind": host.kind},
        "scan_id": inv.scan.id if inv.scan else None,
        # A partial scan can leave out services: say so instead of looking complete.
        "incomplete": bool(inv.scan and inv.scan.status != "ok"),
        "scan_errors": list(inv.scan.errors or []) if inv.scan else [],
        "machine": machine,
        "guest": guest,
        "packages": packages,
        "steps": steps,
        "backup": backup,
        "routes": routes,
        "tasks": tasks,
        # Everything that is down while this host is rebuilt (#87).
        "impact": [
            {
                "id": d["id"],
                "name": inv.entities[d["id"]].name,
                "kind": inv.entities[d["id"]].kind,
                "depth": d["depth"],
            }
            for d in dependents(
                ((src, dst, rel) for src, outs in inv.out.items() for rel, dst in outs), host.id
            )
        ],
    }


def stored_tasks(session: Session, host_id: int) -> list[RunbookTask]:
    return list(session.exec(select(RunbookTask).where(RunbookTask.host_id == host_id)))


def all_runbooks(session: Session) -> list[dict[str, Any]]:
    inv = Inventory(session)
    return [build_runbook(inv, h, stored_tasks(session, h.id)) for h in inv.hosts()]


def failed_sources(scan: Scan | None) -> set[str]:
    """Names of the sources a scan could not read. Errors are stored as "<source>: <message>"."""
    if scan is None or scan.status == "ok":
        return set()
    return {e.split(": ", 1)[0] for e in scan.errors or []}


def host_sources(inv: Inventory, host_id: int) -> list[str]:
    """The sources that contribute to a host's runbook: everything that runs on it, and the
    domains that route to it."""
    members = {e.id for e in inv.subtree(host_id)}
    sources = {inv.entities[i].source for i in members}
    for d in inv.entities.values():
        if d.kind == "domain" and members.intersection(inv.targets(d.id, "routes_to")):
            sources.add(d.source)
    return sorted(sources)


def _refresh_tasks(book: dict[str, Any], stored: list[RunbookTask]) -> list[dict[str, Any]]:
    """Generated tasks from the kept runbook with their current state, plus today's own tasks."""
    done = {t.key: t.done for t in stored}
    generated = [
        {**t, "done": done.get(t["key"], t["done"])} for t in book["tasks"] if not t["custom"]
    ]
    custom = [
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
    return generated + custom


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def export_runbooks(session: Session, max_age_days: int = 14) -> list[dict[str, Any]]:
    """Runbooks for the export. A host whose sources were all read in the latest scan gets a
    fresh runbook. A host that depends on a source the scan missed gets its kept runbook
    instead, marked with `kept_from` (and `stale` once it is older than `max_age_days`);
    without a kept one it gets the fresh one with its warning.

    Only reads: the kept runbooks are updated once per scan by `refresh_runbook_snapshots`."""
    return _runbooks(session, max_age_days, write=False)


def refresh_runbook_snapshots(session: Session) -> None:
    """After a scan: keep the runbook of every host whose sources were all read as the one to
    fall back to, and drop those of hosts a complete scan no longer saw (#48, #129)."""
    _runbooks(session, write=True)


def _runbooks(session: Session, max_age_days: int = 14, *, write: bool) -> list[dict[str, Any]]:
    inv = Inventory(session)
    if inv.scan is None:
        return []
    failed = failed_sources(inv.scan)
    kept = {s.host_id: s for s in session.exec(select(RunbookSnapshot))}
    now = datetime.now(UTC)
    books: list[dict[str, Any]] = []
    present: set[int] = set()

    def use_kept(snap: RunbookSnapshot) -> None:
        book = dict(snap.book)
        book["tasks"] = _refresh_tasks(book, stored_tasks(session, snap.host_id))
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
    if write:
        session.commit()
    return sorted(books, key=lambda b: (b["host"]["name"].lower(), b["host"]["kind"]))
