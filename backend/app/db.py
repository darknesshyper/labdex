from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, MetaData, UniqueConstraint, inspect, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, create_engine

import app.models  # noqa: F401  registers the tables on SQLModel.metadata
from app.config import settings

log = logging.getLogger("labdex.db")
BACKEND_DIR = Path(__file__).resolve().parents[1]
# The first migration: the schema as it was when migrations were introduced.
BASELINE = "0001"

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})
    return _engine


def set_engine(engine: Engine) -> None:
    """Used by tests to point the app at an in-memory database."""
    global _engine
    _engine = engine


def alembic_config(connection: Connection | None = None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["configure_logger"] = False  # keep Labdex's own logging setup
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def _baseline_metadata() -> MetaData:
    """The schema exactly as migration 0001 creates it, read back from a scratch database.
    Not the current models: those may already include later migrations."""
    engine = create_engine("sqlite://")
    with engine.begin() as scratch:
        command.upgrade(alembic_config(scratch), BASELINE)
        metadata = MetaData()
        metadata.reflect(bind=scratch)
    engine.dispose()
    metadata.remove(metadata.tables["alembic_version"])
    return metadata


def _adopt_unversioned(connection: Connection) -> None:
    """A database from before migrations existed: add what it lacks compared with the
    baseline, so it can be stamped as the baseline and upgraded from there."""
    baseline = _baseline_metadata()
    baseline.create_all(connection)  # only creates missing tables
    inspector = inspect(connection)
    for table in baseline.sorted_tables:
        present = {c["name"] for c in inspector.get_columns(table.name)}
        added = {c.name for c in table.columns} - present
        for column in table.columns:
            if column.name in present:
                continue
            kind = column.type.compile(dialect=connection.dialect)
            ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}'
            default = column.server_default
            if default is not None:
                ddl += f" DEFAULT {default.arg}"
                if not column.nullable:
                    ddl += " NOT NULL"
            # SQLite cannot add a NOT NULL column without a default to a table that has
            # rows, so such a column is added nullable and existing rows get NULL.
            for fk in column.foreign_keys:
                ddl += f' REFERENCES "{fk.column.table.name}" ("{fk.column.name}")'
            log.warning("Adding missing column %s.%s", table.name, column.name)
            connection.execute(text(ddl))
        for index in table.indexes:  # indexes of the baseline, also on added columns
            index.create(connection, checkfirst=True)
        # SQLite cannot add a UNIQUE constraint to an existing table; a unique index on the
        # same columns enforces the same rule.
        for unique in table.constraints:
            if isinstance(unique, UniqueConstraint) and added & {c.name for c in unique.columns}:
                cols = ", ".join(f'"{c.name}"' for c in unique.columns)
                name = f"uq_{table.name}_" + "_".join(c.name for c in unique.columns)
                connection.execute(
                    text(f'CREATE UNIQUE INDEX IF NOT EXISTS "{name}" ON "{table.name}" ({cols})')
                )


class DataDirError(RuntimeError):
    """The data directory cannot be used; the message says how to fix it."""


def check_data_dir(path: Path) -> None:
    """Fail early with a fix instead of SQLite's "unable to open database file"."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise DataDirError(f"Cannot create the data directory {path}: {e.strerror}") from e
    if not os.access(path, os.W_OK | os.X_OK):
        uid = os.getuid() if hasattr(os, "getuid") else "?"
        raise DataDirError(
            f"The data directory {path} is not writable for user id {uid}. "
            f"On the Docker host, give it to that user, e.g. "
            f"`sudo chown -R {uid}:{uid} ./data`, then restart Labdex."
        )


def init_db() -> None:
    """Create or upgrade the database to the latest migration."""
    if _engine is None:
        check_data_dir(settings.data_dir)
    with get_engine().begin() as connection:
        migrate(connection)


def migrate(connection: Connection) -> None:
    tables = set(inspect(connection).get_table_names())
    cfg = alembic_config(connection)
    if tables and "alembic_version" not in tables:
        log.info("Database has no migration history yet; adopting it as the baseline")
        _adopt_unversioned(connection)
        command.stamp(cfg, BASELINE)
    command.upgrade(cfg, "head")


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
