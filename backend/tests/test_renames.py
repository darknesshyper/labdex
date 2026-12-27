"""A renamed source keeps its entries, with their notes and runbook tasks."""

import pytest
from sqlmodel import select

from app.collectors import REGISTRY, CollectResult
from app.collectors.base import CollectedEntity
from app.config import SourceConfig
from app.core.analysis.compare import compare_scans
from app.core.analysis.devices import add_relation, save_device
from app.core.analysis.inventory import Inventory
from app.core.scan.run import run_scan
from app.kinds import Rel
from app.models import Change, Entity, Note, RunbookSnapshot, RunbookTask, ScanSource

# What each fake address answers: a list of entries, or an error.
HOMELAB: dict[str, list[CollectedEntity] | Exception] = {}


class Fake:
    def collect(self, source):
        found = HOMELAB[source.options["at"]]
        if isinstance(found, Exception):
            raise found
        # Like the DNS collector: the server itself is named after the source.
        return CollectResult(
            entities=[
                CollectedEntity(e.kind, source.name, source.name, e.attributes)
                if e.kind == "dns_server"
                else e
                for e in found
            ]
        )


@pytest.fixture(autouse=True)
def homelab(monkeypatch):
    monkeypatch.setitem(REGISTRY, "fake", Fake)
    HOMELAB.clear()
    HOMELAB["pve"] = machine("pve1", "web", "db")


def machine(node: str, *guests: str) -> list[CollectedEntity]:
    return [
        CollectedEntity("node", node, node),
        *[CollectedEntity("vm", str(100 + i), name) for i, name in enumerate(guests)],
    ]


def source(name: str, at: str = "pve", **kwargs) -> SourceConfig:
    return SourceConfig(name=name, type="fake", options={"at": at}, **kwargs)


def entities(session) -> dict[int, tuple[str, str]]:
    return {e.id: (e.source, e.name) for e in session.exec(select(Entity))}


def changes(session, scan) -> list[str]:
    return sorted(c.kind for c in session.exec(select(Change).where(Change.scan_id == scan.id)))


def test_renamed_source_keeps_notes_and_tasks(session):
    first = run_scan(session, [source("old")])
    node = session.exec(select(Entity).where(Entity.kind == "node")).one()
    session.add(Note(entity_id=node.id, markdown="do not reboot"))
    session.add(RunbookTask(host_id=node.id, key="custom:1", text="label the disk", done=True))
    session.commit()
    before = set(entities(session))

    second = run_scan(session, [source("new")])

    assert set(entities(session)) == before
    assert {s for s, _ in entities(session).values()} == {"new"}
    assert changes(session, second) == []
    assert set(session.exec(select(ScanSource.source))) == {"new"}
    assert compare_scans(session, first, second) == []
    snapshots = session.exec(select(RunbookSnapshot)).all()
    assert snapshots and all(s.sources == ["new"] for s in snapshots)


@pytest.mark.parametrize("old", ["old", "manual"])
def test_devices_entered_by_hand_stay_as_they_are(session, old):
    """Also when a source has the name that such devices have as their source."""
    first = run_scan(session, [source(old)])
    ups = save_device(session, None, "ups", "ups", ["10.0.10.9"], []).entity_id
    node = session.exec(select(Entity.id).where(Entity.kind == "node")).one()
    add_relation(session, node, ups, Rel.CONNECTED_TO)

    second = run_scan(session, [source("new")])

    assert entities(session)[ups] == ("manual", "ups")
    assert entities(session)[node] == ("new", "pve1")
    assert changes(session, second) == []
    assert compare_scans(session, first, second) == []
    inv = Inventory(session)
    assert inv.targets(node, Rel.CONNECTED_TO) == [ups]
    assert set(session.exec(select(ScanSource.source))) == {"new"}


def test_first_scan_after_rename_fails(session):
    run_scan(session, [source("old")])
    before = set(entities(session))
    HOMELAB["pve"] = OSError("down")
    run_scan(session, [source("new")])
    HOMELAB["pve"] = machine("pve1", "web", "db")

    run_scan(session, [source("new")])

    assert set(entities(session)) == before
    assert {s for s, _ in entities(session).values()} == {"new"}


def test_server_named_after_its_source(session):
    HOMELAB["dns"] = [CollectedEntity("dns_server", "", "", {"address": "10.0.0.53"})]
    run_scan(session, [source("adguard", "dns")])
    before = set(entities(session))

    second = run_scan(session, [source("dns1", "dns")])

    assert entities(session) == {before.pop(): ("dns1", "dns1")}
    assert session.exec(select(Entity.external_id)).one() == "dns1"
    assert changes(session, second) == []


@pytest.mark.parametrize(
    "then",
    [
        machine("pve2", "web", "db"),  # another machine with guests of the same names
        machine("pve1", "mail", "git"),  # mostly other guests
    ],
)
def test_something_else_is_not_taken_for_a_rename(session, then):
    run_scan(session, [source("old")])
    HOMELAB["other"] = then

    second = run_scan(session, [source("new", "other")])

    assert {s for s, _ in entities(session).values()} == {"old", "new"}
    assert changes(session, second) == ["added"] * 3 + ["removed"] * 3


@pytest.mark.parametrize("enabled", [True, False])
def test_source_that_is_still_configured_keeps_its_entries(session, enabled):
    run_scan(session, [source("old")])

    run_scan(session, [source("old", enabled=enabled), source("new")])

    assert sorted(s for s, _ in entities(session).values()) == ["new"] * 3 + ["old"] * 3


def test_no_guess_between_two_candidates(session):
    run_scan(session, [source("a"), source("b")])

    run_scan(session, [source("new")])

    assert sorted(s for s, _ in entities(session).values()) == ["a"] * 3 + ["b"] * 3 + ["new"] * 3


@pytest.mark.parametrize(
    "found",
    [
        machine("pve1", "web", "db"),
        # A second node, so that one machine matches in any case.
        [*machine("pve1", "web", "db", "mail"), CollectedEntity("node", "pve2", "pve2")],
    ],
)
def test_source_named_like_its_machine(session, found):
    HOMELAB["pve"] = found
    run_scan(session, [source("pve1")])
    before = entities(session)

    second = run_scan(session, [source("new")])

    assert entities(session) == {i: ("new", name) for i, (_, name) in before.items()}
    assert changes(session, second) == []
    assert "pve1" in session.exec(select(Entity.external_id)).all()
