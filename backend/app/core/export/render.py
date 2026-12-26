"""Rendering of the Markdown export of the latest scan: one page per entity plus an overview with a Mermaid
topology. Plain relative links, so the folder works on GitHub, in Gitea and as an Obsidian vault.

Attributes are already masked at collection time (see app.core.masking), so the export never
contains more than the UI shows. Notes are included as written.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from sqlmodel import Session, select

from app.config import settings
from app.core.databases import INTRO as DATABASES_INTRO
from app.core.devices import DEVICES_NOTE
from app.core.dns_server import TABLE_TITLES, unreadable_note
from app.core.guest import RECREATE_NOTE, guest_tables, restore_text
from app.core.handbook import build_handbook
from app.core.inventory import Inventory, Link, latest_scan
from app.core.network import network_overview
from app.core.notes import emergency_notes
from app.core.runbook import export_runbooks
from app.core.tags import tags_by_entity
from app.models import Entity, Note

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
    "backup_store": "Backup datastores",
    "dns_server": "DNS servers",
    "monitor": "Monitors",
    "device": "Devices",
}
RELATION_TEXT = {
    "runs_on": "runs on",
    "routes_to": "routes to",
    "depends_on": "depends on",
    "member_of": "member of",
    "resolves_to": "resolves to",
    "backs_up": "backs up",
    "monitors": "monitors",
    "connected_to": "connected to",
}
# "<affected> (<text> <through>)": member_of points the other way, the project contains it.
IMPACT_TEXT = {**RELATION_TEXT, "member_of": "contains", "mounts": "mounts"}
DIAGRAM_HIDDEN = {"dns_record", "dhcp_lease", "backup_store", "monitor"}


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
    return re.sub(r"\r\n?|\n", " ", text.replace("|", "\\|"))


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


_HEADINGS = {"docs": "Documentation", "dns_settings": "DNS settings", "dns_clients": "DNS clients"}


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
        # Rules are read line by line, so they get a block of their own.
        rules = value.get("custom_rules")
        value = {k: v for k, v in value.items() if k != "custom_rules"}
        nested = {
            k: v
            for k, v in value.items()
            if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)
        }
        rows = "\n".join(f"| {k} | {_cell(v)} |" for k, v in value.items() if k not in nested)
        parts = [f"| Key | Value |\n|---|---|\n{rows}"] if rows else []
        parts += [f"**{k}**\n\n{_table(v)}" for k, v in nested.items()]
        if rules:
            parts.append(f"**custom_rules**\n\n{_fence(rules)}")
        return title + "\n\n".join(parts)
    return title + _cell(value)


def _mermaid_label(text: str) -> str:
    return text.replace('"', "#quot;")


def build_export(session: Session) -> dict[str, str]:
    """Relative path -> Markdown for the latest finished scan; empty if there is none."""
    inv = Inventory(session)
    scan = inv.scan
    if scan is None:
        return {}
    entities = inv.by_kind_and_name()
    by_id = inv.entities
    attributes = inv.attributes
    notes = {n.entity_id: n.markdown for n in session.exec(select(Note)) if n.markdown.strip()}
    tags = tags_by_entity(session, scan.id)
    relations = inv.shown_relations()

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

    outgoing: dict[int, list[Link]] = defaultdict(list)
    incoming: dict[int, list[Link]] = defaultdict(list)
    for r in relations:
        outgoing[r.from_id].append(r)
        incoming[r.to_id].append(r)

    def link(entity_id: int, from_path: str) -> str:
        depth = from_path.count("/")
        return f"[{by_id[entity_id].name}]({'../' * depth}{paths[entity_id]})"

    stamp = (scan.finished_at or scan.started_at).replace(microsecond=0)
    # No scan number or time here: every page would change with every scan and bury the real
    # changes in the Git history. The overview names the scan.
    footer = "\n\n---\n_Generated by Labdex. Edits here are overwritten; write notes in Labdex._\n"

    # Markdown pages are assembled from parts; the footer is added last, to every page.
    pages: dict[str, list[str]] = {}
    for e in entities:
        path = paths[e.id]
        lines = [
            f"# {e.name}",
            "",
            f"**Kind:** `{e.kind}` · **Source:** {e.source} · **ID:** `{e.external_id}`",
        ]
        if e.id in tags:
            lines += ["", "**Tags:** " + ", ".join(f"`{t}`" for t in tags[e.id])]
        rel_lines = [
            f"- {RELATION_TEXT.get(r.type, r.type)} {link(r.to_id, path)}" for r in outgoing[e.id]
        ]
        rel_lines += [
            f"- {link(r.from_id, path)} {RELATION_TEXT.get(r.type, r.type)} this"
            for r in incoming[e.id]
        ]
        if rel_lines:
            lines += ["", "## Relations", "", *sorted(rel_lines)]
        affected = inv.dependents(e.id)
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
        pages[path] = ["\n".join(lines)]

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
        pages[path] = [_runbook_md(book, host_page)]
        if host_page:
            pages[host_page].append(f"\n\n[Rebuild runbook](../{path})")

    pages["README.md"] = [
        _overview(scan, entities, relations, paths, stamp),
        "\n\nIP addresses, ports and conflicts: [network.md](network.md)",
    ]
    pages["network.md"] = [_network_md(network_overview(session, scan), paths)]
    emergency = emergency_notes(session).strip()
    if emergency:
        pages["emergency.md"] = [f"# Emergency information\n\n{emergency}"]
        pages["README.md"].append(
            "\n\nRead first when something is down: [emergency.md](emergency.md)"
        )
    if books:
        pages["README.md"].append(
            "\n\n## Rebuild runbooks\n\n"
            + "\n".join(f"- [{b['host']['name']}]({book_paths[b['host']['id']]})" for b in books)
            + "\n\nAll runbooks in one file for offline use: [handbook.html](handbook.html)"
        )
    files = {path: "".join(parts) + footer for path, parts in pages.items()}
    if books:
        files["handbook.html"] = build_handbook(books, scan.id, stamp, emergency)
    return files


def handbook_file(session: Session) -> str | None:
    """Only the offline handbook (#97), without rendering the Markdown pages (#129)."""
    scan = latest_scan(session)
    books = export_runbooks(session, settings.runbook_max_age_days) if scan else []
    if not books:
        return None
    stamp = (scan.finished_at or scan.started_at).replace(microsecond=0)
    return build_handbook(books, scan.id, stamp, emergency_notes(session))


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
    if book.get("notes"):
        lines += ["", "## Notes"]
        for n in book["notes"]:
            lines += ["", f"### {n['name']} ({n['kind'].replace('_', ' ')})", "", n["markdown"]]
    if book.get("guest"):
        g = book["guest"]
        kind = "VM" if book["host"]["kind"] == "vm" else "LXC"
        lines += ["", f"## Recreate the {kind} in Proxmox", ""]
        if g.get("notes"):
            # Proxmox notes are rendered literally: no links or images from the notes field.
            lines += [_fence(str(g["notes"]), "text"), ""]
        if restore := restore_text(g):
            lines += ["### Restore from backup", "", restore[0], "", _fence(restore[1], "sh"), ""]
        lines += [
            RECREATE_NOTE,
            "",
            _fence(g["command"], "sh"),
        ]
        for title, rows in guest_tables(g):
            lines += ["", f"### {title}", "", _table(rows)]
    if book.get("devices"):
        lines += ["", "## Devices it depends on", "", DEVICES_NOTE, ""]
        lines += [_table(book["devices"])]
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
    if book.get("databases"):
        lines += ["", "## Databases", "", DATABASES_INTRO]
        for db in book["databases"]:
            lines += ["", f"### {db['container']} ({db['engine']})"]
            lines += ["", "Dump:", "", _fence(db["dump"], "sh")]
            lines += ["", "Restore:", "", _fence(db["restore"], "sh")]
    for server in book.get("dns_servers") or []:
        lines += ["", f"## Restore DNS server {server['name']}", ""]
        lines += [f"Enter these again in {server['product'] or 'the DNS server'}:"]
        for table in server["tables"]:
            title = TABLE_TITLES.get(table["key"], table["key"])
            lines += ["", f"### {title}", "", _table(table["rows"])]
        if server["custom_rules"]:
            lines += ["", "### Custom rules", "", _fence(server["custom_rules"])]
        if note := unreadable_note(server):
            lines += ["", f"> {note}"]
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
