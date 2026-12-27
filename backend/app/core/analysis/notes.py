"""Your own words in the rebuild runbooks: the notes on entries and one page for emergencies."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, select

from app.core.analysis.inventory import Inventory
from app.models import Entity, Note, Setting

# The free page of the emergency handbook: what no scan can know, such as where the password
# manager is or whom to call.
EMERGENCY_KEY = "emergency_notes"


def emergency_notes(session: Session) -> str:
    row = session.get(Setting, EMERGENCY_KEY)
    return row.value if row else ""


class RunbookNotes:
    """Adds to a runbook the notes on everything it covers."""

    def __init__(self, session: Session, inv: Inventory) -> None:
        self.inv = inv
        self.notes = {
            n.entity_id: n.markdown.strip()
            for n in session.exec(select(Note))
            if n.markdown.strip()
        }
        self.entities = {
            e.id: e for e in session.exec(select(Entity).where(Entity.id.in_(list(self.notes))))
        }

    def add(self, book: dict[str, Any], members: Iterable[int] | None = None) -> dict[str, Any]:
        """A copy of the runbook with `notes`, the host's own first. `members` is what ran on the
        host of a kept runbook, which the latest scan may not know."""
        host = book["host"]["id"]
        if members is None:
            # A kept host can be gone from the latest scan.
            members = [e.id for e in self.inv.subtree(host)] if host in self.inv.entities else []
        ids = {host, *members}
        # By name: a kept route's target may be missing from the latest scan.
        routed = {r["domain"] for r in book["routes"]}
        ids |= {d.id for d in self.inv.by_kind["domain"] if d.name in routed}
        ids |= {s["id"] for s in book["steps"]}
        ids |= {s["id"] for s in book.get("dns_servers") or []}
        found = sorted(
            (self.entities[i] for i in ids if i in self.entities),
            key=lambda e: (e.id != host, e.name.lower(), e.kind),
        )
        notes = [
            {"id": e.id, "kind": e.kind, "name": e.name, "markdown": self.notes[e.id]}
            for e in found
        ]
        return {**book, "notes": notes}
