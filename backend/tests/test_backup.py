"""#93: back up and restore Labdex's own data."""

import io
import json
import sqlite3
import zipfile

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import auth, db
from app.config import Settings, settings
from app.core import data_backup, pipeline
from app.core.data_backup import masked_config
from app.core.schedule import INTERVAL_KEY
from app.models import ApiToken, Entity, Note, Scan, Setting

CONFIG = """
# old password: made-up-comment-secret
sources:
  - name: pve
    type: proxmox
    options:
      host: 10.0.10.2
      token_name: labdex
      token_value: made-up-token
  - name: dns
    type: pihole
    options: {url: "http://admin:made-up-url-pw@10.0.10.3", password: "${LABDEX_SECRET_DNS}"}
  - name: ssh
    type: linux
    options: {host: 10.0.10.4, key_file: /data/ssh/id_ed25519, passwort_pwd: made-up-typo}
notify:
  link: https://labdex.example.lan
  targets:
    - {type: discord, url: "https://discord.example/api/webhooks/1/made-up-hook"}
    - {type: gotify, url: "${LABDEX_SECRET_URL}", token: made-up-gotify}
"""


@pytest.fixture
def live(tmp_path, monkeypatch):
    """A database file, as in production: other connections see what a restore replaced."""
    data = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data)
    monkeypatch.setattr(settings, "config_file", data / "config.yaml")
    monkeypatch.setattr(settings, "config_edit", True)
    monkeypatch.setattr(settings, "scan_interval_hours", 0)
    monkeypatch.setattr(db, "_engine", None)
    from app.main import app

    with TestClient(app, headers={"X-Labdex-CSRF": "1"}) as client:
        yield client
    db.get_engine().dispose()


def write_note(text):
    with Session(db.get_engine()) as s:
        entity = s.exec(select(Entity)).first()
        if entity is None:
            scan = Scan(status="ok")
            s.add(scan)
            s.commit()
            entity = Entity(source="demo", kind="vm", external_id="1", name="media")
            s.add(entity)
            s.commit()
        note = s.get(Note, entity.id) or Note(entity_id=entity.id)
        note.markdown = text
        s.add(note)
        s.commit()


def read_note():
    with Session(db.get_engine()) as s:
        return s.exec(select(Note.markdown)).first()


def download(client, **kw):
    r = client.get("/api/backup", **kw)
    assert r.status_code == 200
    assert int(r.headers["content-length"]) == len(r.content)
    return r.content


def restore(client, content):
    return client.post("/api/backup/restore", content=content)


def files(content):
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def pack(parts):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in parts.items():
            zf.writestr(name, data)
    return out.getvalue()


def edit_db(content, tmp_path, *statements):
    parts = files(content)
    path = tmp_path / "edit.db"
    path.write_bytes(parts["labdex.db"])
    con = sqlite3.connect(path)
    for s in statements:
        con.execute(s)
    con.commit()
    con.close()
    return pack({**parts, "labdex.db": path.read_bytes()})


def leftovers():
    return [p.name for p in settings.data_dir.iterdir() if p.name.startswith(("ba", "re", "up"))]


def test_restore_brings_back_notes_and_keeps_the_previous_database(live):
    write_note("before")
    backup = download(live)
    write_note("after")
    r = restore(live, backup)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "scans": 1,
        "notes": 1,
        "previous": str(settings.data_dir / "labdex.db.before-restore"),
    }
    assert read_note() == "before"
    undo = sqlite3.connect(settings.data_dir / "labdex.db.before-restore")
    assert undo.execute("SELECT markdown FROM note").fetchone() == ("after",)
    undo.close()
    write_note("writable")  # the restored database is in normal use
    assert leftovers() == []


def test_a_backup_skips_the_scan_in_progress(live, tmp_path):
    write_note("x")
    with Session(db.get_engine()) as s:
        s.add(Scan())
        s.commit()
    path = tmp_path / "copy.db"
    path.write_bytes(files(download(live))["labdex.db"])
    con = sqlite3.connect(path)
    assert con.execute("SELECT status FROM scan").fetchall() == [("ok",)]
    con.close()


def test_tokens_are_not_in_the_backup_and_stay_as_they_are(live):
    def tokens():
        with Session(db.get_engine()) as s:
            return [t.name for t in s.exec(select(ApiToken))]

    def add(name):
        with Session(db.get_engine()) as s:
            s.add(ApiToken(name=name, token_hash=f"made-up-hash-{name}"))
            s.commit()

    add("revoked")
    backup = download(live)
    assert b"made-up-hash" not in files(backup)["labdex.db"]
    with Session(db.get_engine()) as s:
        s.delete(s.exec(select(ApiToken)).one())
        s.commit()
    add("current")
    assert restore(live, backup).status_code == 200
    assert tokens() == ["current"]


def test_restore_takes_over_the_scan_interval(live):
    live.put("/api/schedule", json={"interval_hours": 6})
    backup = download(live)
    live.put("/api/schedule", json={"interval_hours": 0})
    assert live.get("/api/schedule").json()["next_run"] is None
    assert restore(live, backup).status_code == 200
    now = live.get("/api/schedule").json()
    assert now["interval_hours"] == 6
    assert now["next_run"]
    with Session(db.get_engine()) as s:
        assert s.get(Setting, INTERVAL_KEY).value == "6.0"


def test_an_older_backup_is_migrated(live, tmp_path):
    write_note("old")
    backup = edit_db(
        download(live),
        tmp_path,
        "DROP TABLE apitoken",
        "DROP TABLE imagecheck",
        "DROP TABLE entitytag",
        "DROP TABLE device",
        "DROP TABLE manualrelation",
        "DROP TABLE acceptedhint",
        "UPDATE alembic_version SET version_num = '0002'",
    )
    assert restore(live, backup).status_code == 200
    assert read_note() == "old"
    with Session(db.get_engine()) as s:
        assert s.exec(select(ApiToken)).all() == []


@pytest.mark.parametrize(
    ("statements", "message"),
    [
        (["UPDATE alembic_version SET version_num = '9999'"], "newer Labdex"),
        (["DELETE FROM alembic_version"], "newer Labdex"),
        (["DROP TABLE alembic_version"], "not from Labdex"),
        (["DROP TABLE note"], "not complete"),
        (["ALTER TABLE note DROP COLUMN markdown"], "not complete"),
        (
            ["CREATE TRIGGER t AFTER INSERT ON note BEGIN DELETE FROM scan; END"],
            "not from Labdex",
        ),
        (["CREATE VIEW v AS SELECT 1"], "not from Labdex"),
    ],
)
def test_databases_that_do_not_fit_are_refused(live, tmp_path, statements, message):
    write_note("mine")
    r = restore(live, edit_db(download(live), tmp_path, *statements))
    assert r.status_code == 422
    assert message in r.json()["detail"]
    assert read_note() == "mine"
    assert not (settings.data_dir / "labdex.db.before-restore").exists()
    assert leftovers() == []


def test_files_that_are_no_backup_are_refused(live):
    write_note("mine")
    good = files(download(live))
    manifest = json.loads(good["labdex.json"])
    bad = [
        b"",
        b"not a zip",
        pack({"labdex.json": good["labdex.json"]}),
        pack({"labdex.db": good["labdex.db"]}),
        pack({**good, "labdex.json": b"[]"}),
        pack({**good, "labdex.json": b"no json"}),
        pack({**good, "labdex.json": json.dumps({**manifest, "format": 2})}),
        pack({**good, "labdex.db": b"no database at all" * 100}),
        pack({**good, "labdex.db": good["labdex.db"][:5000]}),
    ]
    for content in bad:
        r = restore(live, content)
        assert r.status_code == 422, content[:60]
        assert r.json()["detail"]
    assert read_note() == "mine"


def test_size_limits(live, monkeypatch):
    backup = download(live)
    monkeypatch.setattr(data_backup, "MAX_DATABASE", 1000)
    assert "too large" in restore(live, backup).json()["detail"]
    monkeypatch.setattr("app.api.backup_routes.MAX_UPLOAD", 1000)
    assert restore(live, backup).status_code == 413
    assert leftovers() == []


def test_no_restore_during_a_scan(live):
    backup = download(live)
    with pipeline._lock:
        assert restore(live, backup).status_code == 409
        download(live)  # a backup is fine


def test_restore_needs_a_login_or_config_edit(live, monkeypatch):
    settings.config_file.write_text(CONFIG)
    assert "config.yaml" in files(download(live))
    monkeypatch.setattr(settings, "config_edit", False)
    backup = download(live)
    assert set(files(backup)) == {"labdex.json", "labdex.db"}
    assert restore(live, backup).status_code == 403


def test_an_api_token_gets_the_data_without_the_config(live, monkeypatch):
    settings.config_file.write_text(CONFIG)
    monkeypatch.setattr(settings, "auth", "password")
    monkeypatch.setattr(settings, "password_hash", auth.hash_password("pw"))
    monkeypatch.setattr(settings, "api_token", "made-up-token-for-the-tests-0123456789")
    header = {"Authorization": f"Bearer {settings.api_token}"}
    assert live.get("/api/backup").status_code == 401
    backup = download(live, headers=header)
    assert set(files(backup)) == {"labdex.json", "labdex.db"}
    r = live.post("/api/backup/restore", content=backup, headers=header)
    assert r.status_code == 403


def test_config_is_masked(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG)
    text = masked_config(Settings(config_file=path))
    assert "made-up" not in text
    doc = yaml.safe_load(text)
    pve, dns, ssh = (s["options"] for s in doc["sources"])
    assert pve == {"host": "10.0.10.2", "token_name": "labdex", "token_value": "********"}
    assert dns["password"] == "${LABDEX_SECRET_DNS}"
    assert ssh["key_file"] == "/data/ssh/id_ed25519"
    assert doc["notify"]["link"] == "https://labdex.example.lan"
    assert doc["notify"]["targets"][1] == {
        "type": "gotify",
        "url": "${LABDEX_SECRET_URL}",
        "token": "********",
    }


def test_every_secret_option_of_every_source_is_masked(tmp_path):
    from app.core.config_edit import SCHEMA

    path = tmp_path / "config.yaml"
    sources = [
        {"name": t, "type": t, "options": {f.key: "made-up" for f in fields if f.kind == "secret"}}
        for t, fields in SCHEMA.items()
    ]
    path.write_text(yaml.safe_dump({"sources": sources}))
    assert "made-up" not in masked_config(Settings(config_file=path))


def test_a_broken_config_does_not_stop_the_backup(live):
    settings.config_file.write_text("sources: [")
    parts = files(download(live))
    assert "config.yaml" not in parts
    assert json.loads(parts["labdex.json"])["config"] == "unreadable"


def test_restore_into_a_new_installation(live, tmp_path, monkeypatch):
    write_note("moved")
    backup = download(live)
    db.get_engine().dispose()
    monkeypatch.setattr(settings, "data_dir", tmp_path / "new")
    monkeypatch.setattr(db, "_engine", None)
    db.init_db()
    assert read_note() is None
    assert restore(live, backup).status_code == 200
    assert read_note() == "moved"
