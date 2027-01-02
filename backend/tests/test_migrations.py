"""#55: the schema comes from Alembic migrations, and they match the models."""

import json

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel

from app import db


def _diff(engine):
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"render_as_batch": True})
        return compare_metadata(ctx, SQLModel.metadata)


def _head():
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(db.alembic_config()).get_current_head()


def _drop_later_tables(conn):
    """create_all() builds today's schema; a database from before migrations lacks the
    tables that migrations after the baseline add."""
    conn.execute(text("DROP TABLE scansource"))
    conn.execute(text("DROP TABLE apitoken"))
    conn.execute(text("DROP TABLE imagecheck"))
    conn.execute(text("DROP TABLE entitytag"))
    conn.execute(text("DROP TABLE device"))
    conn.execute(text("DROP TABLE manualrelation"))
    conn.execute(text("DROP TABLE acceptedhint"))


def _version(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_fresh_database_matches_the_models(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    db.set_engine(engine)
    db.init_db()
    assert _diff(engine) == [], "models changed: add a migration (see CONTRIBUTING)"
    db.init_db()  # running it again is a no-op
    assert _version(engine) == _head()


def test_database_from_before_migrations_is_adopted(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        _drop_later_tables(conn)
        # Simulate an install from before a table and a column existed.
        conn.execute(text("DROP TABLE runbooksnapshot"))
        conn.execute(text("ALTER TABLE scan DROP COLUMN errors"))
        conn.execute(text("INSERT INTO scan (started_at, status) VALUES ('2026-01-01', 'ok')"))
    db.set_engine(engine)
    db.init_db()
    insp = inspect(engine)
    assert "runbooksnapshot" in insp.get_table_names()
    assert "errors" in {c["name"] for c in insp.get_columns("scan")}
    assert _version(engine) == _head()  # stamped as the baseline, then upgraded
    assert _diff(engine) == []
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM scan")).scalar_one() == 1  # data kept


def test_adoption_follows_the_baseline_not_the_current_models(monkeypatch, tmp_path):
    # A column that a later migration would add must not be created during adoption,
    # or that migration would fail on an adopted database.
    from sqlalchemy import Column, String

    scan = SQLModel.metadata.tables["scan"]
    extra = Column("added_later", String)
    scan.append_column(extra)
    try:
        engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE scan (id INTEGER PRIMARY KEY)"))
            db._adopt_unversioned(conn)
        assert "added_later" not in {c["name"] for c in inspect(engine).get_columns("scan")}
    finally:
        scan._columns.remove(extra)


def test_cli_creates_the_data_dir(monkeypatch, tmp_path):
    from alembic import command

    from app.config import settings

    data_dir = tmp_path / "new" / "dir"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    command.upgrade(db.alembic_config(), "head")
    assert (data_dir / "labdex.db").exists()


def test_adoption_restores_baseline_indexes(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(engine)
    with engine.connect() as conn:
        names = [i["name"] for i in inspect(conn).get_indexes("entity")]
    assert names, "the baseline has indexes on entity"
    with engine.begin() as conn:
        _drop_later_tables(conn)
        for name in names:
            conn.execute(text(f'DROP INDEX "{name}"'))
    db.set_engine(engine)
    db.init_db()
    assert {i["name"] for i in inspect(engine).get_indexes("entity")} == set(names)


def test_added_column_keeps_its_unique_rule(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE runbooktask (id INTEGER PRIMARY KEY, host_id INTEGER)"))
        db._adopt_unversioned(conn)
        conn.execute(text("INSERT INTO runbooktask (host_id, key) VALUES (1, 'a')"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO runbooktask (host_id, key) VALUES (1, 'a')"))


def test_scan_source_backfill(tmp_path):
    """#131: failed sources come from the old error texts, the last success from settings."""
    from alembic import command

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        command.upgrade(db.alembic_config(conn), "0001")
        errors = json.dumps(["nas: timed out", "pve: KeyError: 'host'", "lab: east: refused"])
        conn.execute(
            text(
                "INSERT INTO scan (id, started_at, status, errors) VALUES "
                "(1, '2026-01-01', 'ok', '[]'), (2, '2026-01-02', 'partial', :errors)"
            ),
            {"errors": errors},
        )
        conn.execute(
            text(
                "INSERT INTO setting (key, value) VALUES "
                "('source_last_ok:nas', '1'), ('source_last_ok:docker', '2'), "
                "('source_last_ok:lab: east', '1'), "
                "('source_last_ok:gone', '99'), ('scan_interval_hours', '6')"
            )
        )
        command.upgrade(db.alembic_config(conn), "head")
        rows = conn.execute(
            text("SELECT scan_id, source, status, error FROM scansource ORDER BY scan_id, source")
        ).all()
        settings = [r[0] for r in conn.execute(text("SELECT key FROM setting"))]
    assert rows == [
        (1, "lab: east", "ok", None),
        (1, "nas", "ok", None),
        (2, "docker", "ok", None),
        (2, "lab: east", "failed", "refused"),
        (2, "nas", "failed", "timed out"),
        (2, "pve", "failed", "KeyError: 'host'"),
    ]
    assert settings == ["scan_interval_hours"]
