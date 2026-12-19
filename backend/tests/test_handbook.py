"""#97: all runbooks in one self-contained HTML file for offline use."""

import re

from sqlmodel import Session

from app import db
from app.core.export import build_export
from app.core.runbook import export_runbooks


def test_handbook_has_every_runbook_and_no_external_assets(client):
    # Same source as the export: kept runbooks included, covered hosts left out.
    with Session(db.get_engine()) as session:
        books = [b["host"] for b in export_runbooks(session)]
    assert books

    r = client.get("/api/export/handbook.html")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "attachment" in r.headers["content-disposition"]
    html = r.text
    for b in books:
        assert f'id="host-{b["id"]}"' in html  # a section per host
        assert f'href="#host-{b["id"]}"' in html  # and a TOC entry
    # Works offline: no scripts, stylesheets, images or fonts from anywhere.
    assert "<script" not in html
    assert not re.search(r'(src|href)="(https?:)?//', html)
    assert "@import" not in html and "url(" not in html
    assert "SECRET_PASSWORD" not in html


def test_handbook_escapes_content(client):
    books = client.get("/api/runbooks").json()
    host_id = books[0]["id"]
    r = client.put(
        f"/api/runbooks/{host_id}/tasks",
        json={"text": "<script>alert(1)</script>"},
        headers={"X-Labdex-CSRF": "1"},
    )
    assert r.status_code == 200
    html = client.get("/api/export/handbook.html").text
    assert "<script>alert(1)" not in html


def test_handbook_is_part_of_the_export(client):
    with Session(db.get_engine()) as session:
        files = build_export(session)
    assert "handbook.html" in files
    assert "(handbook.html)" in files["README.md"]


def test_handbook_download_matches_the_export(client):
    from app.core.export import handbook_file

    with Session(db.get_engine()) as session:
        expected = build_export(session)["handbook.html"]
        assert handbook_file(session) == expected
    assert client.get("/api/export/handbook.html").text == expected
