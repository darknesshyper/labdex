"""A rebuild runbook as a list of blocks (headings, tables, code, notes) without any markup.

The Markdown export and the offline handbook render the same list, so a new section is written
here once and both show the same content in the same order. The runbook page of the UI is not
built from it: it is translated and interactive, and reads the runbook itself from the API.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.analysis.databases import INTRO as DATABASES_INTRO
from app.core.analysis.devices import DEVICES_NOTE
from app.core.analysis.dns_server import TABLE_TITLES, unreadable_note
from app.core.analysis.guest import RECREATE_NOTE, guest_tables, restore_text

ROLE_TEXT = {"node": "Proxmox node", "dns": "DNS server", "proxy": "reverse proxy"}

ORDER_INTRO = (
    "If more than one machine is gone, rebuild them in this order: each one comes after what it "
    "needs."
)


def order_note(step: dict[str, Any]) -> str:
    """Why a host has its place in the rebuild order: "DNS server; needs pve1"."""
    parts = [ROLE_TEXT[role] for role in step["roles"]]
    if step["needs"]:
        parts.append("needs " + ", ".join(n["name"] for n in step["needs"]))
    return "; ".join(parts)


@dataclass(frozen=True)
class Literal:
    """A piece of a text that is shown as code, such as a path."""

    text: str


type Text = str | list[str | Literal]


@dataclass(frozen=True)
class Heading:
    text: str
    level: int = 1  # 1: a section of the runbook, 2: a part of it
    kind: str | None = None  # the entity kind, shown next to the name


@dataclass(frozen=True)
class Paragraph:
    text: Text


@dataclass(frozen=True)
class Note:
    """Something the reader must not miss."""

    text: Text
    label: str | None = None


@dataclass(frozen=True)
class UserNote:
    """A note written in Labdex, in Markdown."""

    markdown: str


@dataclass(frozen=True)
class Fields:
    values: dict[str, Any]


@dataclass(frozen=True)
class Table:
    rows: list[dict[str, Any]]

    @property
    def columns(self) -> list[str]:
        """Every key of every row: a row can miss one that the others have."""
        return list(dict.fromkeys(k for row in self.rows for k in row))


@dataclass(frozen=True)
class Code:
    text: str
    lang: str = ""


@dataclass(frozen=True)
class File:
    path: str
    content: str


@dataclass(frozen=True)
class Entries:
    """A list of entities as (name, kind)."""

    items: list[tuple[str, str]]


@dataclass(frozen=True)
class Tasks:
    items: list[dict[str, Any]]


type Block = Heading | Paragraph | Note | UserNote | Fields | Table | Code | File | Entries | Tasks


def runbook_blocks(book: dict[str, Any]) -> list[Block]:
    """Everything below the title of a runbook. A kept runbook can come from an older version of
    Labdex, so sections that were added later are read with `get`."""
    return [
        *_warnings(book),
        Heading("Machine"),
        Fields(book["machine"]),
        *_notes(book.get("notes") or []),
        *(_guest(book["guest"], book["host"]["kind"]) if book.get("guest") else []),
        *_devices(book.get("devices") or []),
        *_impact(book.get("impact") or []),
        *_software(book),
        *_backup(book["backup"]),
        *_steps(book["steps"]),
        *_databases(book.get("databases") or []),
        *(b for server in book.get("dns_servers") or [] for b in _dns_server(server)),
        *_routes(book["routes"]),
        Heading("Open tasks"),
        Tasks(book["tasks"]),
    ]


def _warnings(book: dict[str, Any]) -> list[Block]:
    """Why parts of this runbook may be missing or older than the rest of the export."""
    blocks: list[Block] = []
    if book.get("incomplete"):
        blocks.append(
            Note(
                "the last scan could not read every source, so parts of this host may be "
                "missing. " + "; ".join(book.get("scan_errors") or []),
                "Incomplete",
            )
        )
    if kept := book.get("kept_from"):
        failed: list[str | Literal] = []
        for source in kept["failed"]:
            failed += [", ", Literal(source)] if failed else [Literal(source)]
        blocks.append(
            Note(
                [
                    "the latest scan could not read ",
                    *failed,
                    ", so this is the last complete runbook for this host.",
                ],
                f"Kept from scan {kept['scan_id']} ({kept['started_at'][:10]})",
            )
        )
        if kept.get("stale"):
            blocks.append(
                Note(
                    "this runbook has not been refreshed for a while. Fix the source and scan "
                    "again.",
                    "Outdated",
                )
            )
    return blocks


def _notes(notes: list[dict[str, Any]]) -> list[Block]:
    if not notes:
        return []
    blocks: list[Block] = [Heading("Notes")]
    for n in notes:
        blocks += [Heading(n["name"], 2, n["kind"]), UserNote(n["markdown"])]
    return blocks


def _guest(guest: dict[str, Any], kind: str) -> list[Block]:
    blocks: list[Block] = [Heading(f"Recreate the {'VM' if kind == 'vm' else 'LXC'} in Proxmox")]
    if guest.get("notes"):
        # Proxmox notes are shown literally: no links or images from the notes field.
        blocks.append(Code(str(guest["notes"]), "text"))
    if restore := restore_text(guest):
        text, command = restore
        blocks += [Heading("Restore from backup", 2), Paragraph(text), Code(command, "sh")]
    blocks += [Paragraph(RECREATE_NOTE), Code(guest["command"], "sh")]
    for title, rows in guest_tables(guest):
        blocks += [Heading(title, 2), Table(rows)]
    return blocks


def _devices(devices: list[dict[str, Any]]) -> list[Block]:
    if not devices:
        return []
    return [Heading("Devices it depends on"), Paragraph(DEVICES_NOTE), Table(devices)]


def _impact(impact: list[dict[str, Any]]) -> list[Block]:
    if not impact:
        return []
    return [Heading("Down while rebuilding"), Entries([(d["name"], d["kind"]) for d in impact])]


def _software(book: dict[str, Any]) -> list[Block]:
    docker = book["machine"].get("docker_version")
    if not book["packages"] and not docker:
        return []
    blocks: list[Block] = [Heading("Packages")]
    if book["packages"]:
        blocks += [
            Paragraph("Installed by hand on top of the base system:"),
            Code("apt install " + " ".join(book["packages"]), "sh"),
        ]
    if docker:
        blocks.append(
            Paragraph(f"Install Docker Engine {docker} or newer with the Compose plugin.")
        )
    return blocks


def _backup(rows: list[dict[str, Any]]) -> list[Block]:
    if not rows:
        return []
    return [
        Heading("Restore data"),
        Paragraph("Restore these from your backup first:"),
        Table(rows),
    ]


def _steps(steps: list[dict[str, Any]]) -> list[Block]:
    if not steps:
        return []
    blocks: list[Block] = [Heading("Services, in start order")]
    for i, step in enumerate(steps, 1):
        blocks.append(Heading(f"{i}. {step['name']}", 2))
        if step["type"] == "compose":
            blocks.append(Paragraph(f"Compose project with {', '.join(step['containers'])}."))
        for f in step["files"]:
            if f.get("content"):
                blocks.append(File(f["path"], f["content"]))
            else:
                error = f" was not readable: {f.get('error')}"
                blocks.append(Note([Literal(str(f.get("path"))), error]))
        blocks.append(Code(step["command"], "sh"))
    return blocks


def _databases(dumps: list[dict[str, Any]]) -> list[Block]:
    if not dumps:
        return []
    blocks: list[Block] = [Heading("Databases"), Paragraph(DATABASES_INTRO)]
    for db in dumps:
        blocks += [
            Heading(db["container"], 2, db["engine"]),
            Paragraph("Dump:"),
            Code(db["dump"], "sh"),
            Paragraph("Restore:"),
            Code(db["restore"], "sh"),
        ]
    return blocks


def _dns_server(server: dict[str, Any]) -> list[Block]:
    blocks: list[Block] = [
        Heading(f"Restore DNS server {server['name']}"),
        Paragraph(f"Enter these again in {server['product'] or 'the DNS server'}:"),
    ]
    for table in server["tables"]:
        title = TABLE_TITLES.get(table["key"], table["key"])
        blocks += [Heading(title, 2), Table(table["rows"])]
    if server["custom_rules"]:
        blocks += [Heading("Custom rules", 2), Code(server["custom_rules"])]
    if note := unreadable_note(server):
        blocks.append(Note(note))
    return blocks


def _routes(routes: list[dict[str, Any]]) -> list[Block]:
    return [Heading("Reverse proxy routes"), Table(routes)] if routes else []
