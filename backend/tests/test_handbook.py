"""#97: all runbooks in one self-contained HTML file for offline use."""

import re
from html import unescape

from sqlmodel import Session

from app import db
from app.core.analysis.runbook import export_runbooks
from app.core.output.export import build_export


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
    from app.core.output.export import handbook_file

    with Session(db.get_engine()) as session:
        expected = build_export(session)["handbook.html"]
        assert handbook_file(session) == expected
    assert client.get("/api/export/handbook.html").text == expected


def test_handbook_and_markdown_have_the_same_sections(client):
    with Session(db.get_engine()) as session:
        files = build_export(session)
        books = export_runbooks(session)
    handbook = files["handbook.html"]
    for book in books:
        name = book["host"]["name"]
        page = next(
            text
            for path, text in files.items()
            if path.startswith("runbook/") and text.startswith(f"# Rebuild {name}\n")
        )
        start = handbook.index(f'id="host-{book["host"]["id"]}"')
        section = handbook[start : handbook.index("</section>", start)]
        in_markdown = re.findall(r"^## (.+)$", re.sub(r"(?ms)^```.*?^```", "", page), re.MULTILINE)
        assert "Machine" in in_markdown and "Open tasks" in in_markdown
        assert [unescape(h) for h in re.findall(r"<h3>(.*?)</h3>", section)] == in_markdown


def test_handbook_table_shows_columns_the_first_row_lacks():
    from app.core.output.handbook import _table
    from app.core.output.runbook_blocks import Table

    html = _table(Table([{"name": "a"}, {"name": "b", "address": "10.0.0.2"}]))
    assert "<th>address</th>" in html and "<td>10.0.0.2</td>" in html


def test_docker_version_has_a_heading_without_packages(client):
    # It would otherwise read as part of the section before it.
    with Session(db.get_engine()) as session:
        page = build_export(session)["runbook/docker-01.md"]
    assert "## Packages\n\nInstall Docker Engine" in page
