"""Markdown export of the latest scan: one page per entity plus an overview with a Mermaid
topology. Plain relative links, so the folder works on GitHub, in Gitea and as an Obsidian vault.

Attributes are already masked at collection time (see app.core.masking), so the export never
contains more than the UI shows. Notes are included as written.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import threading
import zipfile
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlmodel import Session, select

from app.config import ExportConfig, settings
from app.core.guest import RECREATE_NOTE, guest_tables
from app.core.handbook import build_handbook
from app.core.impact import dependents
from app.core.network import network_overview
from app.core.runbook import export_runbooks
from app.models import Entity, EntitySnapshot, Note, Relation, Scan

log = logging.getLogger("labdex.export")

KIND_TITLES = {
    "node": "Proxmox nodes",
    "vm": "Virtual machines",
    "lxc": "LXC containers",
    "docker_host": "Docker hosts",
    "linux_host": "Linux hosts",
    "container": "Containers",
    "compose_project": "Compose projects",
    "service": "Services",
    "domain": "Domains",
    "dns_record": "DNS records",
    "dhcp_lease": "DHCP leases",
}
RELATION_TEXT = {
    "runs_on": "runs on",
    "routes_to": "routes to",
    "depends_on": "depends on",
    "member_of": "member of",
    "resolves_to": "resolves to",
}
# "<affected> (<text> <through>)": member_of points the other way, the project contains it.
IMPACT_TEXT = {**RELATION_TEXT, "member_of": "contains", "mounts": "mounts"}
MANIFEST = ".labdex-export"
DIAGRAM_HIDDEN = {"dns_record", "dhcp_lease"}


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", value.lower()).strip("-.")
    return slug or "item"


def _cell(value: Any) -> str:
    """One table cell: scalars as text, small structures inline, pipes and newlines escaped."""
    if value is None or value == "" or value == []:
        text = "–"
    elif isinstance(value, bool):
        text = "yes" if value else "no"
    elif isinstance(value, list) and all(not isinstance(v, (dict, list)) for v in value):
        text = ", ".join(str(v) for v in value)
    elif isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _fence(content: str, lang: str = "") -> str:
    ticks = "```"
    while ticks in content:
        ticks += "`"
    return f"{ticks}{lang}\n{content.rstrip()}\n{ticks}"


def _lang(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    return {".yaml": "yaml", ".yml": "yaml", ".service": "ini", ".timer": "ini"}.get(suffix, "")


def _table(rows: list[dict[str, Any]]) -> str:
    keys = list(dict.fromkeys(k for row in rows for k in row))
    lines = ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
    lines += ["| " + " | ".join(_cell(row.get(k)) for k in keys) + " |" for row in rows]
    return "\n".join(lines)


_HEADINGS = {"docs": "Documentation"}


def _section(name: str, value: Any) -> str:
    """One attribute section as Markdown: key/value table, list table or file blocks."""
    heading = _HEADINGS.get(name) or name.replace("_", " ").capitalize()
    title = f"## {heading}\n\n"
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        if all("content" in v for v in value):  # Compose files, unit files
            blocks = []
            for f in value:
                head = f"**`{f.get('path', '')}`**"
                body = (
                    f"> {f['error']}"
                    if f.get("error")
                    else _fence(f.get("content") or "", _lang(f.get("path", "")))
                )
                blocks.append(f"{head}\n\n{body}")
            return title + "\n\n".join(blocks)
        return title + _table(value)
    if isinstance(value, dict):
        nested = {
            k: v
            for k, v in value.items()
            if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)
        }
        rows = "\n".join(f"| {k} | {_cell(v)} |" for k, v in value.items() if k not in nested)
        parts = [f"| Key | Value |\n|---|---|\n{rows}"] if rows else []
        parts += [f"**{k}**\n\n{_table(v)}" for k, v in nested.items()]
        return title + "\n\n".join(parts)
    return title + _cell(value)


def _mermaid_label(text: str) -> str:
    return text.replace('"', "#quot;")


def build_export(session: Session) -> dict[str, str]:
    """Relative path -> Markdown for the latest finished scan; empty if there is none."""
    scan = session.exec(
        select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
    ).first()
    if scan is None:
        return {}
    # Membership comes from the scan's snapshots: `last_seen_scan` can already point to a
    # scan that finished later.
    in_scan = select(EntitySnapshot.entity_id).where(EntitySnapshot.scan_id == scan.id)
    entities = session.exec(
        select(Entity).where(Entity.id.in_(in_scan)).order_by(Entity.kind, Entity.name)
    ).all()
    by_id = {e.id: e for e in entities}
    attributes = {
        s.entity_id: s.attributes
        for s in session.exec(select(EntitySnapshot).where(EntitySnapshot.scan_id == scan.id))
    }
    notes = {n.entity_id: n.markdown for n in session.exec(select(Note)) if n.markdown.strip()}
    relations = [
        r
        for r in session.exec(select(Relation).where(Relation.scan_id == scan.id))
        if r.from_id in by_id and r.to_id in by_id
    ]

    # Stable, unique file names per kind: name, plus the source if two share it.
    paths: dict[int, str] = {}
    taken: set[str] = set()
    for e in entities:
        path = f"{e.kind}/{_slug(e.name)}.md"
        n = 0
        while path in taken:  # a name can repeat across sources; ids keep them apart
            n += 1
            path = f"{e.kind}/{_slug(e.name)}-{_slug(e.source)}-{e.id}{'-' + str(n) if n > 1 else ''}.md"
        taken.add(path)
        paths[e.id] = path

    edge_list = [(r.from_id, r.to_id, r.type) for r in relations]
    outgoing: dict[int, list[Relation]] = defaultdict(list)
    incoming: dict[int, list[Relation]] = defaultdict(list)
    for r in relations:
        outgoing[r.from_id].append(r)
        incoming[r.to_id].append(r)

    def link(entity_id: int, from_path: str) -> str:
        depth = from_path.count("/")
        return f"[{by_id[entity_id].name}]({'../' * depth}{paths[entity_id]})"

    stamp = (scan.finished_at or scan.started_at).replace(microsecond=0)
    footer = f"\n\n---\n_Generated by Labdex from scan {scan.id} ({_iso(stamp)}). Edits here are overwritten; write notes in Labdex._\n"

    files: dict[str, str] = {}
    for e in entities:
        path = paths[e.id]
        lines = [
            f"# {e.name}",
            "",
            f"**Kind:** `{e.kind}` · **Source:** {e.source} · **ID:** `{e.external_id}`",
        ]
        rel_lines = [
            f"- {RELATION_TEXT.get(r.type, r.type)} {link(r.to_id, path)}" for r in outgoing[e.id]
        ]
        rel_lines += [
            f"- {link(r.from_id, path)} {RELATION_TEXT.get(r.type, r.type)} this"
            for r in incoming[e.id]
        ]
        if rel_lines:
            lines += ["", "## Relations", "", *sorted(rel_lines)]
        affected = dependents(edge_list, e.id)
        if affected:
            lines += ["", "## If this goes down", "", "These stop working or lose a part:", ""]
            lines += [
                f"{'  ' * (d['depth'] - 1)}- {link(d['id'], path)} "
                f"({IMPACT_TEXT.get(d['via'], d['via'])} {by_id[d['through']].name})"
                for d in affected
            ]
        if e.id in notes:
            lines += ["", "## Notes", "", notes[e.id].strip()]
        for key, value in (attributes.get(e.id) or {}).items():
            lines += ["", _section(key, value)]
        files[path] = "\n".join(lines) + footer

    books = export_runbooks(session, settings.runbook_max_age_days)
    book_paths: dict[int, str] = {}
    taken: set[str] = set()
    for book in books:
        host = book["host"]
        path = f"runbook/{_slug(host['name'])}.md"
        if path in taken:
            base = f"runbook/{_slug(host['name'])}-{host['kind']}-{host['id']}"
            path, n = f"{base}.md", 2
            while path in taken:
                path, n = f"{base}-{n}.md", n + 1
        taken.add(path)
        book_paths[host["id"]] = path
    for book in books:
        path = book_paths[book["host"]["id"]]
        host_page = paths.get(book["host"]["id"])
        files[path] = _runbook_md(book, host_page) + footer
        if host_page:
            files[host_page] = files[host_page].replace(
                footer, f"\n\n[Rebuild runbook](../{path})" + footer, 1
            )

    files["README.md"] = (
        _overview(scan, entities, relations, paths, stamp)
        + "\n\nIP addresses, ports and conflicts: [network.md](network.md)"
        + footer
    )
    files["network.md"] = _network_md(network_overview(session, scan), paths) + footer
    if books:
        files["handbook.html"] = build_handbook(books, scan.id, stamp)
        files["README.md"] = files["README.md"].replace(
            footer,
            "\n\n## Rebuild runbooks\n\n"
            + "\n".join(f"- [{b['host']['name']}]({book_paths[b['host']['id']]})" for b in books)
            + "\n\nAll runbooks in one file for offline use: [handbook.html](handbook.html)"
            + footer,
            1,
        )
    return files


def handbook_file(session: Session) -> str | None:
    """Only the offline handbook (#97), without rendering the Markdown pages (#129)."""
    scan = session.exec(
        select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
    ).first()
    books = export_runbooks(session, settings.runbook_max_age_days) if scan else []
    if not books:
        return None
    stamp = (scan.finished_at or scan.started_at).replace(microsecond=0)
    return build_handbook(books, scan.id, stamp)


def _kept_note(kept: dict[str, Any]) -> list[str]:
    """Why this runbook is older than the rest of the export."""
    date = kept["started_at"][:10]
    lines = [
        f"> **Kept from scan {kept['scan_id']} ({date}):** the latest scan could not read "
        + ", ".join(f"`{s}`" for s in kept["failed"])
        + ", so this is the last complete runbook for this host.",
    ]
    if kept.get("stale"):
        lines += [
            ">",
            (
                "> **Outdated:** this runbook has not been refreshed for a while. Fix the "
                "source and scan again."
            ),
        ]
    return [*lines, ""]


def _runbook_md(book: dict[str, Any], host_page: str | None) -> str:
    """A host's rebuild runbook as a Markdown checklist."""
    host = book["host"]
    title = f"[{host['name']}](../{host_page})" if host_page else host["name"]
    lines = [
        f"# Rebuild {host['name']}",
        "",
        f"If {title} dies, this is how to rebuild it from the last scan.",
        "",
        *(
            [
                "> **Incomplete:** the last scan could not read every source, so parts of this "
                "host may be missing. " + "; ".join(book.get("scan_errors") or []),
                "",
            ]
            if book.get("incomplete")
            else []
        ),
        *(_kept_note(book["kept_from"]) if book.get("kept_from") else []),
        "## Machine",
        "",
        "| Key | Value |",
        "|---|---|",
        *(f"| {k} | {_cell(v)} |" for k, v in book["machine"].items()),
    ]
    if book.get("guest"):
        g = book["guest"]
        kind = "VM" if book["host"]["kind"] == "vm" else "LXC"
        lines += ["", f"## Recreate the {kind} in Proxmox", ""]
        if g.get("notes"):
            # Proxmox notes are rendered literally: no links or images from the notes field.
            lines += [_fence(str(g["notes"]), "text"), ""]
        lines += [
            RECREATE_NOTE,
            "",
            _fence(g["command"], "sh"),
        ]
        for title, rows in guest_tables(g):
            lines += ["", f"### {title}", "", _table(rows)]
    if book.get("impact"):
        lines += ["", "## Down while rebuilding", ""]
        lines += [f"- {d['name']} ({d['kind'].replace('_', ' ')})" for d in book["impact"]]
    if book["packages"]:
        lines += [
            "",
            "## Packages",
            "",
            "Installed by hand on top of the base system:",
            "",
            _fence("apt install " + " ".join(book["packages"]), "sh"),
        ]
    if "docker_version" in book["machine"]:
        version = book["machine"]["docker_version"]
        lines += ["", f"Install Docker Engine {version} or newer with the Compose plugin."]
    if book["backup"]:
        lines += ["", "## Restore data", "", "Restore these from your backup first:", ""]
        lines += [_table(book["backup"])]
    if book["steps"]:
        lines += ["", "## Services, in start order"]
        for i, step in enumerate(book["steps"], 1):
            lines += ["", f"### {i}. {step['name']}"]
            if step["type"] == "compose":
                lines += ["", f"Compose project with {', '.join(step['containers'])}."]
            for f in step["files"]:
                if f.get("content"):
                    lines += ["", f"**`{f['path']}`**", "", _fence(f["content"], _lang(f["path"]))]
                else:
                    lines += ["", f"> `{f.get('path')}` was not readable: {f.get('error')}"]
            lines += ["", _fence(step["command"], "sh")]
    if book["routes"]:
        lines += ["", "## Reverse proxy routes", ""]
        lines += [_table(book["routes"])]
    lines += ["", "## Open tasks", ""]
    lines += [f"- [{'x' if t['done'] else ' '}] {t['text']}" for t in book["tasks"]]
    return "\n".join(lines)


def _network_md(net: dict[str, Any], paths: dict[int, str]) -> str:
    """IP addresses, ports and conflicts as one page (#86)."""

    def esc(text: Any) -> str:
        return _cell(text).replace("[", "\\[").replace("]", "\\]")

    def ref(e: dict[str, Any]) -> str:
        return f"[{esc(e['name'])}]({paths[e['id']]})" if e["id"] in paths else esc(e["name"])

    lines = ["# Network", ""]
    if net.get("incomplete"):
        lines += [
            "> **Incomplete:** the last scan could not read every source, so addresses and "
            "conflicts from those sources are missing. " + "; ".join(net.get("errors") or []),
            "",
        ]
    if net["conflicts"]:
        lines += ["## Conflicts", ""]
        for c in net["conflicts"]:
            who = ", ".join(ref(e) for e in c["entities"])
            if c["type"] == "ip":
                lines.append(f"- **{c['ip']}** is used by {who}")
            else:
                lines.append(
                    f"- **{c['port']}/{c['proto']}** on {ref(c['machine'])} is used by {who}"
                )
        lines.append("")
    lines += ["## IP addresses", "", "| Address | Used by | Named by |", "|---|---|---|"]
    for a in net["addresses"]:
        flag = " ⚠" if a["conflict"] else ""
        used = ", ".join(ref(e) for e in a["used_by"])
        named = ", ".join(f"{ref(e)} ({e['via']})" for e in a["named_by"])
        lines.append(f"| `{a['ip']}`{flag} | {used} | {named} |")
    for m in net["ports"]:
        lines += ["", f"## Ports on {ref(m['machine'])}", "", "| Port | Bound to | Used by |"]
        lines.append("|---|---|---|")
        for p in m["ports"]:
            process = p["by"].get("process")
            by = ref(p["by"]) + (f" ({esc(process)})" if process else "")
            flag = " ⚠" if p["conflict"] else ""
            lines.append(f"| `{p['port']}/{p['proto']}`{flag} | `{p['address'] or '*'}` | {by} |")
    return "\n".join(lines)


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _overview(scan, entities, relations, paths, stamp) -> str:
    groups: dict[str, list[Entity]] = defaultdict(list)
    for e in entities:
        groups[e.kind].append(e)
    lines = [
        "# Homelab documentation",
        "",
        f"Scan {scan.id} · {_iso(stamp)} · status **{scan.status}** · {len(entities)} items",
    ]
    if scan.errors:
        lines += ["", "> [!WARNING]", "> Some sources failed in this scan:"]
        lines += [f"> - {err}" for err in scan.errors]
    lines += ["", "## Topology", "", "```mermaid", "flowchart LR"]
    # DNS records and DHCP leases would flood the diagram; they have their own pages.
    drawn = {e.id for e in entities if e.kind not in DIAGRAM_HIDDEN}
    for e in entities:
        if e.id in drawn:
            lines.append(f'  n{e.id}["{_mermaid_label(e.name)}<br/><small>{e.kind}</small>"]')
    for r in relations:
        if r.from_id not in drawn or r.to_id not in drawn:
            continue
        lines.append(f"  n{r.from_id} -->|{RELATION_TEXT.get(r.type, r.type)}| n{r.to_id}")
    lines.append("```")
    for kind in sorted(
        groups, key=lambda k: list(KIND_TITLES).index(k) if k in KIND_TITLES else 99
    ):
        lines += ["", f"## {KIND_TITLES.get(kind, kind)}", ""]
        lines += [f"- [{e.name}]({paths[e.id]})" for e in groups[kind]]
    return "\n".join(lines)


def export_zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in sorted(files.items()):
            zf.writestr(f"labdex/{path}", content)
    return buffer.getvalue()


def write_export(files: dict[str, str], target: Path, remove_stale: bool = True) -> list[str]:
    """Write the files into `target` and remove files of the previous export that are gone.

    Labdex only touches files it wrote itself (listed in the manifest): an existing file it
    does not own stops the export, and symlinks are never followed. Returns every path that
    was written or removed, relative to `target`."""
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    manifest = target / MANIFEST
    previous = (
        {p for p in manifest.read_text(encoding="utf-8").split("\n") if p}
        if manifest.is_file() and not manifest.is_symlink()
        else set()
    )

    def inside(rel: str) -> Path:
        path = target / rel
        # Check the folder, not the leaf: a symlinked leaf must not redirect to its target.
        if not path.parent.resolve().is_relative_to(root) or ".." in Path(rel).parts:
            raise RuntimeError(f"{rel} lies outside the export folder")
        return path

    foreign = [
        rel
        for rel in sorted(files)
        if rel not in previous and (inside(rel).exists() or inside(rel).is_symlink())
    ]
    if foreign:
        raise RuntimeError(
            f"{target} already contains files Labdex did not write ({', '.join(foreign[:5])}); "
            "use an empty folder or a subfolder for the export"
        )

    touched: list[str] = []
    kept = sorted(previous - set(files)) if not remove_stale else []
    for stale in sorted(previous - set(files)) if remove_stale else []:
        path = inside(stale)
        if path.is_symlink() or path.is_file():
            path.unlink()  # removes the link itself, never what it points to
            touched.append(stale)
    for rel, content in files.items():
        path = inside(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        path.write_text(content, encoding="utf-8")
        touched.append(rel)
    if manifest.is_symlink():
        manifest.unlink()
    # Kept pages stay owned by Labdex, so a later complete scan can still retire them.
    manifest.write_text("\n".join(sorted({*files, *kept})) + "\n", encoding="utf-8")
    return [*touched, MANIFEST]


# Variables that would point git at another repository than the export folder.
_GIT_LOCATION_VARS = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
}


def git_publish(target: Path, paths: list[str], message: str, push: bool) -> str:
    """Commit the export in an existing Git working copy and optionally push it.

    Only `paths` (what `write_export` touched) are staged and committed; other changes in the
    working copy, staged or not, stay out of the commit. Returns 'unchanged', 'committed' or
    'pushed'. Credentials come from the working copy's own setup (SSH key or credential
    helper), never from Labdex."""
    env = {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_VARS}

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "--literal-pathspecs", "-C", str(target), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )

    def run(*args: str) -> subprocess.CompletedProcess:
        result = git(*args)
        if result.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {result.stderr.strip()}")
        return result

    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        raise RuntimeError(
            f"{target} is not a Git working copy; run 'git clone' or 'git init' there first"
        )
    # A removed file that Git never tracked has nothing to commit and would break the pathspec.
    tracked = set(run("ls-files", "-z", "--", *paths).stdout.split("\0"))
    paths = [p for p in paths if (target / p).exists() or p in tracked]
    run("add", "-A", "--", *paths)
    diff = git("diff", "--cached", "--quiet", "--", *paths)
    if diff.returncode == 0:
        if push:
            # An earlier push may have failed after its commit; deliver it now.
            run("push", "-q")
        return "unchanged"
    if diff.returncode != 1:
        raise RuntimeError(f"git diff failed: {diff.stderr.strip()}")
    # The working copy's own identity wins; Labdex only fills in when none is configured.
    identity = (
        []
        if git("config", "user.email").stdout.strip()
        else ["-c", "user.name=Labdex", "-c", "user.email=labdex@localhost"]
    )
    run(*identity, "commit", "-q", "-m", message, "--", *paths)
    if not push:
        return "committed"
    run("push", "-q")
    return "pushed"


def export_after_scan(session: Session, load_config: Callable[[], ExportConfig | None]) -> None:
    """Called after every scan. Failures, including a broken `export:` section in the config,
    are logged and never raised: the scan has already been saved and must stay usable."""
    try:
        config = load_config()
    except Exception:
        log.exception("Could not read the export settings")
        return
    if config is None or config.dir is None:
        return
    # Manual and scheduled scans run in different threads; one export at a time keeps the
    # folder and its Git history consistent.
    with _export_lock:
        _export(session, config)


_export_lock = threading.Lock()


def _export(session: Session, config: ExportConfig) -> None:
    try:
        scan = session.exec(
            select(Scan).where(Scan.status != "running").order_by(Scan.id.desc())
        ).first()
        if scan is None or scan.status == "failed":
            return  # nothing was observed; keep the published documentation as it is
        files = build_export(session)
        # After a partial scan, pages of sources that failed are kept rather than retired:
        # not seeing something is not the same as it being gone.
        touched = write_export(files, config.dir, remove_stale=scan.status == "ok")
        if config.git.commit:
            result = git_publish(config.dir, touched, config.git.message, config.git.push)
            log.info("Export to %s: %s", config.dir, result)
    except Exception:
        log.exception("Export to %s failed", config.dir)
