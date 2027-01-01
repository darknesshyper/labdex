"""Offline emergency handbook (issue #97).

When the homelab is down, Labdex is down with it. This renders every rebuild runbook into one
self-contained HTML file: no scripts, no external requests, readable on a phone and printable
to PDF with one host per page. It uses the same runbooks as the Markdown export, so secrets
are already masked.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any, assert_never

from app.core.analysis.rebuild_order import rebuild_order
from app.core.output.runbook_blocks import (
    ORDER_INTRO,
    Block,
    Code,
    Entries,
    Fields,
    File,
    Heading,
    Literal,
    Note,
    Paragraph,
    Table,
    Tasks,
    Text,
    UserNote,
    order_note,
    runbook_blocks,
)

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


def _table(table: Table) -> str:
    head = "".join(f"<th>{_e(k)}</th>" for k in table.columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{_cell(row.get(k))}</td>" for k in table.columns) + "</tr>"
        for row in table.rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _pre(text: str) -> str:
    return f"<pre><code>{_e(text)}</code></pre>"


def _anchor(host: dict[str, Any]) -> str:
    return f"host-{host['id']}"


def _text(text: Text) -> str:
    if isinstance(text, str):
        return _e(text)
    return "".join(f"<code>{_e(t.text)}</code>" if isinstance(t, Literal) else _e(t) for t in text)


def _titled(name: str, kind: str | None) -> str:
    if not kind:
        return _e(name)
    return f'{_e(name)} <span class="muted">{_e(kind.replace("_", " "))}</span>'


def _block(block: Block) -> str:
    match block:
        case Heading(text, level, kind):
            return f"<h{level + 2}>{_titled(text, kind)}</h{level + 2}>"
        case Paragraph(text):
            return f"<p>{_text(text)}</p>"
        case Note(text, label):
            strong = f"<strong>{_e(label)}:</strong> " if label else ""
            return f'<p class="note">{strong}{_text(text)}</p>'
        case UserNote(markdown):
            return f'<p class="text">{_e(markdown)}</p>'
        case Fields(values):
            rows = "".join(
                f"<tr><th>{_e(k)}</th><td>{_cell(v)}</td></tr>" for k, v in values.items()
            )
            return f"<table><tbody>{rows}</tbody></table>"
        case Table():
            return _table(block)
        case Code(text):
            return _pre(text)
        case File(path, content):
            return f"<p><code>{_e(path)}</code></p>\n{_pre(content)}"
        case Entries(items):
            return "<ul>" + "".join(f"<li>{_titled(*item)}</li>" for item in items) + "</ul>"
        case Tasks(items):
            rows = "".join(f"<li>{'☑' if t['done'] else '☐'} {_e(t['text'])}</li>" for t in items)
            return f'<ul class="tasks">{rows}</ul>'
        case _:
            assert_never(block)


def _host(book: dict[str, Any]) -> str:
    host = book["host"]
    return "\n".join(
        [
            f'<section class="host" id="{_anchor(host)}">',
            f"<h2>Rebuild {_e(host['name'])}</h2>",
            f'<p class="muted">{_e(host["kind"])}</p>',
            *(_block(b) for b in runbook_blocks(book)),
            "</section>",
        ]
    )


def _step(step: dict[str, Any]) -> str:
    name = _e(step["name"])
    if step["runbook"]:
        name = f'<a href="#{_anchor(step)}">{name}</a>'
    note = "; ".join(filter(None, [step["kind"] if step["runbook"] else "", order_note(step)]))
    return f'{name} <span class="muted">{_e(note)}</span>'


def build_handbook(
    books: list[dict[str, Any]], scan_id: int, stamp: datetime, emergency: str = ""
) -> str:
    """One HTML file with every runbook and a table of contents, in the order to rebuild them."""
    when = stamp.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    order = rebuild_order(books)
    toc = "".join(f"<li>{_step(step)}</li>" for step in order)
    by_id = {b["host"]["id"]: b for b in books}
    hosts = (
        "\n".join(_host(by_id[s["id"]]) for s in order if s["runbook"])
        or "<p>No runbooks in this scan.</p>"
    )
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
{first}<nav aria-label="Hosts"><h2>Hosts</h2><p>{_e(ORDER_INTRO)}</p><ol>{toc}</ol></nav>
{hosts}
</main>
</body>
</html>
"""
