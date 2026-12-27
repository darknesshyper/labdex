"""A small way to write a scan for tests that read an `Inventory`."""

from app.core.analysis.inventory import Inventory
from app.models import Entity, EntitySnapshot, Relation, Scan


class Homelab:
    def __init__(self, session, status="ok", errors=()):
        self.session = session
        self.scan = Scan(status=status, errors=list(errors))
        session.add(self.scan)
        session.flush()

    def add(self, kind, name, runs_on=None, source="lab", external_id=None, **attributes):
        entity = Entity(
            source=source,
            kind=kind,
            external_id=external_id or name,
            name=name,
            last_seen_scan=self.scan.id,
        )
        self.session.add(entity)
        self.session.flush()
        self.session.add(
            EntitySnapshot(
                entity_id=entity.id, scan_id=self.scan.id, attributes=attributes, hash="x"
            )
        )
        if runs_on:
            self.session.add(
                Relation(scan_id=self.scan.id, from_id=entity.id, to_id=runs_on.id, type="runs_on")
            )
        self.session.flush()
        return entity

    def inventory(self):
        return Inventory(self.session)
