"""Back up and restore what Labdex itself stores (issue #93).

A backup is a ZIP file with

- ``labdex.json``: what the file is, and the version that made it;
- ``labdex.db``: a consistent copy of the database, without the API tokens;
- ``config.yaml``: for reading and for a new start, with every password and token masked.
  Only for people who may see the configuration.

Restoring replaces the database only. ``config.yaml`` stays as it is, because the copy in the
backup has no secrets, and so do the API tokens: a token that was revoked after the backup
must not work again.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

import yaml
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel

from app.config import ConfigError, Settings
from app.core.config_edit import SCHEMA, is_env_ref, is_secret
from app.core.masking import MASK, is_secret_name, mask_text
from app.db import alembic_config, get_engine, migrate
from app.version import VERSION

log = logging.getLogger("labdex.backup")

FORMAT = 1
MANIFEST, DATABASE, CONFIG = "labdex.json", "labdex.db", "config.yaml"
MAX_UPLOAD = 1024**3
MAX_DATABASE = 4 * 1024**3  # unpacked, so a small ZIP cannot fill the disk
MAX_MANIFEST = 64 * 1024
UNDO_FILE = "labdex.db.before-restore"
_CHUNK = 1024 * 1024
_CONFIG_HEADER = (
    "# From a Labdex backup. Passwords and tokens are masked and comments are left out:\n"
    "# fill in the masked values before you use this file.\n"
)


class BackupError(ValueError):
    """The uploaded file cannot be restored. The message says why."""


# --- Making a backup ------------------------------------------------------------------------


def write_backup(target: IO[bytes], settings: Settings, include_config: bool) -> None:
    """Write the ZIP to ``target``. Works while Labdex is in use, also during a scan."""
    manifest = {
        "app": "labdex",
        "format": FORMAT,
        "version": VERSION,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "config": "left out",
    }
    config = None
    if include_config:
        try:
            config = masked_config(settings)
            manifest["config"] = "masked" if config is not None else "missing"
        except ConfigError as exc:  # the data still deserves a backup
            log.warning("Backup without config.yaml: %s", exc)
            manifest["config"] = "unreadable"
    with tempfile.TemporaryDirectory(prefix="backup-", dir=settings.data_dir) as tmp:
        copy = Path(tmp) / DATABASE
        with _live() as live:
            _copy(live, copy)
        with _open(copy) as db:
            db.execute("DELETE FROM apitoken")
            # A scan in progress has only this row so far; it would look unfinished forever.
            db.execute("DELETE FROM scan WHERE status = 'running'")
            db.commit()
            db.execute("VACUUM")  # deleted rows would stay readable in the file otherwise
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(MANIFEST, json.dumps(manifest, indent=2) + "\n")
            zf.write(copy, DATABASE)
            if config is not None:
                zf.writestr(CONFIG, config)


def masked_config(settings: Settings) -> str | None:
    """config.yaml without secrets, or None if there is none. Comments are dropped: a
    commented-out password cannot be told from other text. ``${VAR}`` references stay."""
    if not settings.config_file.exists():
        return None
    raw = settings.raw_config()
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "sources" and isinstance(value, list):
            out[key] = [_mask_source(entry) for entry in value]
        else:
            # The address of a notification target can be the secret itself (Discord, Slack).
            out[key] = _mask(value, also=("url",) if key == "notify" else ())
    return _CONFIG_HEADER + yaml.safe_dump(out, sort_keys=False, allow_unicode=True)


def _mask_source(entry: Any) -> Any:
    if not isinstance(entry, dict):
        return _mask(entry)
    source_type = str(entry.get("type", ""))
    known = {f.key for f in SCHEMA.get(source_type, [])}
    out = {}
    for key, value in entry.items():
        if key != "options" or not isinstance(value, dict):
            out[key] = _mask(value)
            continue
        out[key] = {
            k: _hide(v)
            if is_secret(source_type, str(k)) or (k not in known and is_secret_name(str(k)))
            else _mask(v)
            for k, v in value.items()
        }
    return out


def _mask(value: Any, also: tuple[str, ...] = ()) -> Any:
    if isinstance(value, dict):
        return {
            k: _hide(v) if k in also or is_secret_name(str(k)) else _mask(v, also)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_mask(v, also) for v in value]
    return mask_text(value) if isinstance(value, str) else value


def _hide(value: Any) -> Any:
    """A secret value; an empty one or a ${VAR} reference tells nothing and is useful."""
    return value if value in (None, "") or is_env_ref(value) else MASK


# --- Restoring ------------------------------------------------------------------------------


def restore_backup(archive: Path, settings: Settings) -> dict[str, Any]:
    """Replace the database with the one in ``archive``. Call it while no scan can run.

    Everything is checked and migrated in a copy first; the live database is then replaced in
    one SQLite transaction. The previous one is kept as ``labdex.db.before-restore``."""
    with tempfile.TemporaryDirectory(prefix="restore-", dir=settings.data_dir) as tmp:
        new = Path(tmp) / DATABASE
        manifest = _unpack(archive, new)
        _check_database(new, str(manifest.get("version", "?"))[:50])
        _migrate_copy(new)
        with _live() as live:
            undo = Path(tmp) / UNDO_FILE
            _copy(live, undo)
            tokens = live.execute(
                "SELECT id, name, token_hash, created_at, last_used_at FROM apitoken"
            ).fetchall()
            live.rollback()
            with _open(new) as db:
                db.execute("DELETE FROM apitoken")
                db.executemany(
                    "INSERT INTO apitoken (id, name, token_hash, created_at, last_used_at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    tokens,
                )
                db.commit()
                counts = {
                    "scans": db.execute("SELECT count(*) FROM scan").fetchone()[0],
                    "notes": db.execute(
                        "SELECT count(*) FROM note WHERE trim(markdown) != ''"
                    ).fetchone()[0],
                }
                os.chmod(undo, 0o600)
                os.replace(undo, settings.data_dir / UNDO_FILE)
                db.backup(live)
    log.info("Restored a backup; the previous database is %s", settings.data_dir / UNDO_FILE)
    return {**counts, "previous": str(settings.data_dir / UNDO_FILE)}


def _unpack(archive: Path, target: Path) -> dict[str, Any]:
    not_ours = BackupError("This is not a Labdex backup (a ZIP file from “Download backup”)")
    try:
        with zipfile.ZipFile(archive) as zf:
            with zf.open(MANIFEST) as f:
                manifest = json.loads(f.read(MAX_MANIFEST))
            if not isinstance(manifest, dict) or manifest.get("app") != "labdex":
                raise not_ours
            if manifest.get("format") != FORMAT:
                raise BackupError(
                    "This backup has a format this version does not know. Update Labdex first"
                )
            with zf.open(DATABASE) as src, target.open("wb") as dst:
                size = 0
                while chunk := src.read(_CHUNK):
                    size += len(chunk)
                    if size > MAX_DATABASE:
                        raise BackupError("The database in this backup is too large")
                    dst.write(chunk)
    except BackupError:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise BackupError("The file is damaged or not a ZIP file") from None
    except (KeyError, ValueError, RuntimeError, NotImplementedError):
        # A missing file, no JSON, a password or an unknown compression: not made by Labdex.
        raise not_ours from None
    return manifest


def _check_database(path: Path, version: str) -> None:
    damaged = BackupError("The database in this backup is damaged")
    try:
        with _open(path) as db:
            if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise damaged
            # Labdex only has plain tables and indexes. A trigger or view would run with
            # Labdex's own statements later on.
            for kind, sql in db.execute("SELECT type, sql FROM sqlite_master"):
                words = (sql or "").upper().split()[:2]
                if kind not in ("table", "index") or words == ["CREATE", "VIRTUAL"]:
                    raise BackupError("The database in this backup is not from Labdex")
            revisions = [r for (r,) in db.execute("SELECT version_num FROM alembic_version")]
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            raise BackupError("The database in this backup is not from Labdex") from None
        raise damaged from None
    except sqlite3.DatabaseError:
        raise damaged from None
    known = {s.revision for s in ScriptDirectory.from_config(alembic_config()).walk_revisions()}
    if len(revisions) != 1 or revisions[0] not in known:
        raise BackupError(
            f"This backup is from a newer Labdex ({version}, this is {VERSION}). Update Labdex first"
        )


def _migrate_copy(path: Path) -> None:
    """Bring an older backup to the current schema, and make sure nothing is missing."""
    engine = create_engine(f"sqlite:///{path}", poolclass=NullPool)
    try:
        with engine.begin() as connection:
            migrate(connection)
            inspector = inspect(connection)
            present = set(inspector.get_table_names())
            for table in SQLModel.metadata.sorted_tables:
                columns = (
                    {c["name"] for c in inspector.get_columns(table.name)}
                    if table.name in present
                    else set()
                )
                if not {c.name for c in table.columns} <= columns:
                    raise BackupError("The database in this backup is not complete")
    except SQLAlchemyError as exc:
        log.warning("A backup could not be migrated: %s", exc.__class__.__name__)
        raise BackupError("The database in this backup cannot be brought up to date") from None
    finally:
        engine.dispose()


# --- SQLite helpers -------------------------------------------------------------------------


@contextmanager
def _live() -> Iterator[sqlite3.Connection]:
    """The driver connection of the running database, for SQLite's backup API."""
    connection = get_engine().raw_connection()
    try:
        yield connection.driver_connection
    finally:
        connection.close()


@contextmanager
def _open(path: Path) -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        yield db
    finally:
        db.close()


def _copy(source: sqlite3.Connection, path: Path) -> None:
    with _open(path) as target:
        source.backup(target)
