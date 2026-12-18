"""#55: the schema comes from Alembic migrations, and they match the models."""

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
