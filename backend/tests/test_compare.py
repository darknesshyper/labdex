"""Comparing any two scans (issue #99)."""

import yaml
from sqlmodel import select

from app.config import SourceConfig
from app.core.analysis.compare import compare_scans
from app.core.scan.run import run_scan
from app.models import Change, EntitySnapshot, ScanSource


def _scan(session, tmp_path, images, name="lab"):
    """One scan of a homelab with these containers; None makes the source fail."""
    path = tmp_path / f"{name}.yaml"
    if images is None:
        path.unlink(missing_ok=True)
    else:
        entities = [
            {"kind": "container", "id": n, "name": n, "attributes": {"image": {"reference": ref}}}
            for n, ref in images.items()
        ]
        path.write_text(yaml.safe_dump({"entities": entities, "relations": []}))
    return run_scan(session, [SourceConfig(name=name, type="demo", options={"file": str(path)})])


def _kinds(changes):
    return {c["entity"]["name"]: c["kind"] for c in changes}


def test_each_entity_is_listed_once_with_the_combined_diff(session, tmp_path):
    first = _scan(session, tmp_path, {"app": "app:1", "old": "old:1", "same": "same:1"})
    _scan(session, tmp_path, {"app": "app:2", "brief": "brief:1", "same": "same:2"})
    last = _scan(session, tmp_path, {"app": "app:3", "new": "new:1", "same": "same:1"})

    changes = compare_scans(session, first, last)
    # "brief" came and went in between, "same" is back to what it was.
    assert _kinds(changes) == {"app": "modified", "new": "added", "old": "removed"}
    app = next(c for c in changes if c["entity"]["name"] == "app")
    assert app["diff"] == {"image.reference": {"old": "app:1", "new": "app:3"}}


def test_a_failed_source_counts_with_what_it_last_had(session, tmp_path):
    first = _scan(session, tmp_path, {"app": "app:1", "gone": "gone:1"})
    _scan(session, tmp_path, {"app": "app:2"})
    failed = _scan(session, tmp_path, None)
    last = _scan(session, tmp_path, {"app": "app:3"})
    assert failed.status == "failed"

    assert _kinds(compare_scans(session, first, failed)) == {"app": "modified", "gone": "removed"}
    assert compare_scans(session, failed, last)[0]["diff"] == {
        "image.reference": {"old": "app:2", "new": "app:3"}
    }


def test_nothing_is_guessed_when_the_last_read_is_no_longer_kept(session, tmp_path):
    first = _scan(session, tmp_path, {"app": "app:1"})
    failed = _scan(session, tmp_path, None)
    last = _scan(session, tmp_path, {"app": "app:1", "new": "new:1"})
    for table in (EntitySnapshot, ScanSource):  # as retention does with an old scan
        for row in session.exec(select(table).where(table.scan_id == first.id)):
            session.delete(row)
    session.commit()
    # "app" existed before the failed scan, so it is not new; "new" really is.
    assert _kinds(compare_scans(session, failed, last)) == {"new": "added"}


def test_nothing_is_guessed_when_a_scan_before_the_failed_one_was_deleted(session, tmp_path):
    first = _scan(session, tmp_path, {"app": "app:1"})
    empty = _scan(session, tmp_path, {})  # "app" was removed here
    failed = _scan(session, tmp_path, None)
    last = _scan(session, tmp_path, {})
    assert compare_scans(session, failed, last) == []
    assert _kinds(compare_scans(session, first, failed)) == {"app": "removed"}
    # Retention keeps the scan an entity was last seen in, but not the empty one after it.
    for table in (Change, ScanSource):
        for row in session.exec(select(table).where(table.scan_id == empty.id)):
            session.delete(row)
    session.delete(empty)
    session.commit()
    assert compare_scans(session, failed, last) == []


def test_a_source_removed_from_the_config_is_reported_as_removed(session, tmp_path):
    first = _scan(session, tmp_path, {"app": "app:1"}, name="a")
    last = _scan(session, tmp_path, {"web": "web:1"}, name="b")
    assert _kinds(compare_scans(session, first, last)) == {"app": "removed", "web": "added"}


def test_api_checks_the_two_scans(client):
    first = client.get("/api/scans").json()[0]["id"]
    second = client.post("/api/scans").json()["id"]
    get = lambda **p: client.get("/api/changes", params=p)
    assert get(**{"from": first, "to": second}).json() == []
    assert get(**{"from": first}).status_code == 200  # to the latest scan
    assert get(**{"from": second, "to": first}).status_code == 422
    assert get(to=second).status_code == 422
    assert get(**{"from": 999, "to": second}).status_code == 404
    ids = [
        s["id"]
        for s in client.get("/api/scans", params={"limit": 1, "include": [first, 999]}).json()
    ]
    assert ids == [second, first]
