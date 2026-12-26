"""Offline emergency handbook (issue #97).

When the homelab is down, Labdex is down with it. This renders every rebuild runbook into one
self-contained HTML file: no scripts, no external requests, readable on a phone and printable
to PDF with one host per page. It uses the same runbooks as the Markdown export, so secrets
are already masked.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any

from app.core import databases
from app.core.devices import DEVICES_NOTE
from app.core.dns_server import TABLE_TITLES, unreadable_note
from app.core.guest import RECREATE_NOTE, guest_tables, restore_text

STYLE = """
:root { color-scheme: light dark; --line: #d4d4d8; --muted: #52525b; --soft: #f4f4f5;
  --accent: #b45309; }
@media (prefers-color-scheme: dark) {
  :root { --line: #3f3f46; --muted: #a1a1aa; --soft: #18181b; --accent: #f59e0b; }
  body { background: #09090b; color: #e4e4e7; }
}
* { box-sizing: border-box; }
body { font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0 auto;
  max-width: 60rem; padding: 1rem; }
h1 { font-size: 1.6rem; margin: 0 0 .25rem; }
h2 { font-size: 1.35rem; margin: 2.5rem 0 .5rem; border-bottom: 2px solid var(--accent);
  padding-bottom: .25rem; }
h3 { font-size: 1.05rem; margin: 1.5rem 0 .4rem; }
h4 { font-size: .95rem; margin: 1rem 0 .3rem; }
p, li { margin: .3rem 0; }
.muted { color: var(--muted); font-size: .9rem; }
.text { white-space: pre-wrap; overflow-wrap: anywhere; }
.note { border-left: 4px solid var(--accent); background: var(--soft); padding: .5rem .75rem;
  margin: .75rem 0; }
table { border-collapse: collapse; width: 100%; margin: .5rem 0; font-size: .9rem; }
th, td { border: 1px solid var(--line); padding: .25rem .5rem; text-align: left;
  vertical-align: top; overflow-wrap: anywhere; }
pre { background: var(--soft); border: 1px solid var(--line); padding: .6rem; overflow-x: auto;
  font-size: .8rem; white-space: pre-wrap; overflow-wrap: anywhere; }
code { font-family: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace; }
nav ol { columns: 2 16rem; padding-left: 1.25rem; }
a { color: inherit; }
ul.tasks { list-style: none; padding-left: 0; }
@media print {
  /* Paper is white: print light even when the screen is dark. */
  :root { color-scheme: light; --line: #a1a1aa; --muted: #3f3f46; --soft: #f4f4f5;
    --accent: #b45309; }
  body { max-width: none; padding: 0; font-size: 11pt; background: #fff; color: #000; }
  nav { break-after: page; }
  section.host { break-before: page; }
  pre { white-space: pre-wrap; }
  a { text-decoration: none; }
}
"""


def _e(value: Any) -> str:
    return escape(str(value), quote=True)


def _cell(value: Any) -> str:
    if value in (None, "", [], {}):
        return "–"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(_e(v) for v in value)
    if isinstance(value, dict):
        return ", ".join(f"{_e(k)}: {_e(v)}" for k, v in value.items())
    return _e(value)


def _table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    keys = list(rows[0])
    head = "".join(f"<th>{_e(k)}</th>" for k in keys)
    body = "".join(
        "<tr>" + "".join(f"<td>{_cell(r.get(k, ''))}</td>" for k in keys) + "</tr>" for r in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _pre(text: str) -> str:
    return f"<pre><code>{_e(text)}</code></pre>"


def _anchor(book: dict[str, Any]) -> str:
    host = book["host"]
    return f"host-{host['id']}"


def _host(book: dict[str, Any]) -> str:
    host = book["host"]
    out = [
        f'<section class="host" id="{_anchor(book)}">',
        f"<h2>Rebuild {_e(host['name'])}</h2>",
        f'<p class="muted">{_e(host["kind"])}</p>',
    ]
    if book.get("incomplete"):
        errors = "; ".join(book.get("scan_errors") or [])
        out.append(
            '<p class="note"><strong>Incomplete:</strong> the last scan could not read every '
            f"source, so parts of this host may be missing. {_e(errors)}</p>"
        )
    kept = book.get("kept_from")
    if kept:
        failed = ", ".join(kept["failed"])
        out.append(
            f'<p class="note"><strong>Kept from scan {_e(kept["scan_id"])} '
            f"({_e(kept['started_at'][:10])}):</strong> the latest scan could not read "
            f"{_e(failed)}, so this is the last complete runbook for this host.</p>"
        )
        if kept.get("stale"):
            out.append(
                '<p class="note"><strong>Outdated:</strong> this runbook has not been '
                "refreshed for a while.</p>"
            )
    if book["machine"]:
        out.append("<h3>Machine</h3>")
        out.append(
            "<table><tbody>"
            + "".join(
                f"<tr><th>{_e(k)}</th><td>{_cell(v)}</td></tr>" for k, v in book["machine"].items()
            )
            + "</tbody></table>"
        )
    if book.get("notes"):
        out.append("<h3>Notes</h3>")
        for n in book["notes"]:
            out += [
                f"<h4>{_e(n['name'])} <span class=muted>{_e(n['kind'])}</span></h4>",
                f'<p class="text">{_e(n["markdown"])}</p>',
            ]
    if book.get("guest"):
        g = book["guest"]
        kind = "VM" if book["host"]["kind"] == "vm" else "LXC"
        out.append(f"<h3>Recreate the {kind} in Proxmox</h3>")
        if g.get("notes"):
            out.append(f"<blockquote>{_e(g['notes'])}</blockquote>")
        if restore := restore_text(g):
            out += ["<h4>Restore from backup</h4>", f"<p>{_e(restore[0])}</p>", _pre(restore[1])]
        out += [
            f"<p>{RECREATE_NOTE}</p>",
            _pre(g["command"]),
        ]
        for title, rows in guest_tables(g):
            out += [f"<h4>{_e(title)}</h4>", _table(rows)]
    if book.get("devices"):
        out += [
            "<h3>Devices it depends on</h3>",
            f"<p>{DEVICES_NOTE}</p>",
            _table(book["devices"]),
        ]
    if book["packages"]:
        out += [
            "<h3>Packages</h3>",
            "<p>Installed by hand on top of the base system:</p>",
            _pre("apt install " + " ".join(book["packages"])),
        ]
    if "docker_version" in book["machine"]:
        out.append(
            f"<p>Install Docker Engine {_e(book['machine']['docker_version'])} or newer with "
            "the Compose plugin.</p>"
        )
    if book["backup"]:
        out += ["<h3>Restore data</h3>", "<p>Restore these from your backup first:</p>"]
        out.append(_table(book["backup"]))
    if book["steps"]:
        out.append("<h3>Services, in start order</h3>")
        for i, step in enumerate(book["steps"], 1):
            out.append(f"<h4>{i}. {_e(step['name'])}</h4>")
            if step["type"] == "compose":
                out.append(f"<p>Compose project with {_e(', '.join(step['containers']))}.</p>")
            for f in step["files"]:
                if f.get("content"):
                    out += [f"<p><code>{_e(f['path'])}</code></p>", _pre(f["content"])]
                else:
                    out.append(
                        f'<p class="note"><code>{_e(f.get("path"))}</code> was not readable: '
                        f"{_e(f.get('error'))}</p>"
                    )
            out.append(_pre(step["command"]))
    if book.get("databases"):
        out += ["<h3>Databases</h3>", f"<p>{databases.INTRO}</p>"]
        for db in book["databases"]:
            out += [
                f"<h4>{_e(db['container'])} <span class=muted>{_e(db['engine'])}</span></h4>",
                "<p>Dump:</p>",
                _pre(db["dump"]),
                "<p>Restore:</p>",
                _pre(db["restore"]),
            ]
    for server in book.get("dns_servers") or []:
        out += [
            f"<h3>Restore DNS server {_e(server['name'])}</h3>",
            f"<p>Enter these again in {_e(server['product'] or 'the DNS server')}:</p>",
        ]
        for table in server["tables"]:
            title = TABLE_TITLES.get(table["key"], table["key"])
            out += [f"<h4>{_e(title)}</h4>", _table(table["rows"])]
        if server["custom_rules"]:
            out += ["<h4>Custom rules</h4>", _pre(server["custom_rules"])]
        if note := unreadable_note(server):
            out.append(f'<p class="note">{_e(note)}</p>')
    if book.get("impact"):
        out.append("<h3>Down while rebuilding</h3><ul>")
        out += [
            f"<li>{_e(d['name'])} <span class=muted>{_e(d['kind'])}</span></li>"
            for d in book["impact"]
        ]
        out.append("</ul>")
    if book["routes"]:
        out += ["<h3>Reverse proxy routes</h3>", _table(book["routes"])]
    if book["tasks"]:
        out.append('<h3>Tasks</h3><ul class="tasks">')
        out += [f"<li>{'☑' if t['done'] else '☐'} {_e(t['text'])}</li>" for t in book["tasks"]]
        out.append("</ul>")
    out.append("</section>")
    return "\n".join(out)


def build_handbook(
    books: list[dict[str, Any]], scan_id: int, stamp: datetime, emergency: str = ""
) -> str:
    """One HTML file with every runbook and a table of contents."""
    when = stamp.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    toc = "".join(
        f'<li><a href="#{_anchor(b)}">{_e(b["host"]["name"])}</a> '
        f'<span class="muted">{_e(b["host"]["kind"])}</span></li>'
        for b in books
    )
    hosts = "\n".join(_host(b) for b in books) or "<p>No runbooks in this scan.</p>"
    first = ""
    if emergency.strip():
        first = (
            '<section id="emergency"><h2>Emergency information</h2>'
            f'<p class="text">{_e(emergency.strip())}</p></section>\n'
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Labdex emergency handbook</title>
<style>{STYLE}</style>
</head>
<body>
<header>
<h1>Emergency handbook</h1>
<p class="muted">How to rebuild every host, from Labdex scan {_e(scan_id)} ({_e(when)}).
Keep a copy outside the homelab: on your phone, in the cloud or printed.</p>
</header>
<main>
{first}<nav aria-label="Hosts"><h2>Hosts</h2><ol>{toc}</ol></nav>
{hosts}
</main>
</body>
</html>
"""
