"""Notes and the emergency page in the rebuild runbooks and the offline handbook."""

from sqlmodel import Session, select

from app import db
from app.core.output.export import build_export, handbook_file
from app.core.scan.run import run_scan
from app.models import Entity, Note, Setting
from tests.test_runbook_keep import _broken, _source


def _note(session, name, text):
    entity = session.exec(select(Entity).where(Entity.name == name)).one()
    session.add(Note(entity_id=entity.id, markdown=text))
    session.commit()


def test_notes_of_everything_on_a_host_are_in_its_runbook(tmp_path, session):
    a = _source(tmp_path, "dockera", ["app-a"])
    b = _source(tmp_path, "dockerb", ["app-b"])
    run_scan(session, [a, b])
    _note(session, "app-a", "Run the migration <first>.")
    _note(session, "dockera", "Lives in the cellar.")

    files = build_export(session)
    page = files["runbook/dockera.md"]
    # The host's own note comes first.
    assert page.index("Lives in the cellar.") < page.index("Run the migration <first>.")
    assert "## Notes" not in files["runbook/dockerb.md"]
    html = handbook_file(session)
    assert "Run the migration &lt;first&gt;." in html


def test_a_kept_runbook_shows_todays_notes(tmp_path, session):
    run_scan(session, [_source(tmp_path, "dockerb", ["app-b"])])
    build_export(session)
    run_scan(session, [_broken("dockerb"), _source(tmp_path, "other", [])])
    _note(session, "app-b", "Written after the source went down.")

    page = build_export(session)["runbook/dockerb.md"]
    assert "Kept from scan" in page
    assert "Written after the source went down." in page


def test_emergency_page_is_exported_only_when_written(tmp_path, session):
    run_scan(session, [_source(tmp_path, "dockera", ["app-a"])])
    files = build_export(session)
    assert "emergency.md" not in files
    assert "Emergency information" not in files["handbook.html"]

    session.add(Setting(key="emergency_notes", value="Router: <cellar>"))
    session.commit()
    files = build_export(session)
    assert "Router: <cellar>" in files["emergency.md"]
    assert "(emergency.md)" in files["README.md"]
    assert "Router: &lt;cellar&gt;" in files["handbook.html"]


def test_emergency_and_notes_over_the_api(client):
    assert client.get("/api/emergency").json() == {"markdown": ""}
    assert client.put("/api/emergency", json={"markdown": "Call Sam"}).status_code == 200
    assert client.get("/api/emergency").json() == {"markdown": "Call Sam"}
    assert "Call Sam" in client.get("/api/export/handbook.html").text

    host = client.get("/api/runbooks").json()[0]["id"]
    assert client.get(f"/api/runbooks/{host}").json()["notes"] == []
    client.put(f"/api/entities/{host}/note", json={"markdown": "Check the fuse"})
    with Session(db.get_engine()) as session:
        assert session.get(Note, host)
    notes = client.get(f"/api/runbooks/{host}").json()["notes"]
    assert [n["markdown"] for n in notes] == ["Check the fuse"]
