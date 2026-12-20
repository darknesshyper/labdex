"""Result of each source per scan (#131).

Fills the table from what older versions stored: failed sources from the error texts
("<source>: <message>") and the last successful scan of each source from the
``source_last_ok:<name>`` settings, which are removed afterwards.

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LAST_OK_PREFIX = "source_last_ok:"


def upgrade() -> None:
    table = op.create_table(
        "scansource",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scan_id", sa.Integer(), nullable=False),
        sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("error", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("entities", sa.Integer(), nullable=True),
        sa.Column("seconds", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["scan_id"], ["scan.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scan_id", "source"),
    )
    with op.batch_alter_table("scansource", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_scansource_scan_id"), ["scan_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_scansource_source"), ["source"], unique=False)

    conn = op.get_bind()
    # Source names may contain ": " themselves, so match the longest name Labdex has seen.
    known = {r[0] for r in conn.execute(sa.text("SELECT DISTINCT source FROM entity"))}
    known |= {
        r[0][len(LAST_OK_PREFIX) :]
        for r in conn.execute(
            sa.text("SELECT key FROM setting WHERE key LIKE :p"), {"p": LAST_OK_PREFIX + "%"}
        )
    }
    rows: dict[tuple[int, str], dict] = {}
    for scan_id, status, errors in conn.execute(
        sa.text("SELECT id, status, errors FROM scan WHERE status != 'running'")
    ):
        for text in _json_list(errors):
            name, message = _split_error(str(text), known)
            rows[(scan_id, name)] = {
                "scan_id": scan_id,
                "source": name,
                "status": "failed",
                "error": message or "Unknown error",
            }
    scans = {r[0] for r in conn.execute(sa.text("SELECT id FROM scan"))}
    for key, value in conn.execute(
        sa.text("SELECT key, value FROM setting WHERE key LIKE :p"), {"p": LAST_OK_PREFIX + "%"}
    ):
        name = key[len(LAST_OK_PREFIX) :]
        if value.isdigit() and int(value) in scans and (int(value), name) not in rows:
            rows[(int(value), name)] = {
                "scan_id": int(value),
                "source": name,
                "status": "ok",
                "error": None,
            }
    if rows:
        op.bulk_insert(table, list(rows.values()))
    conn.execute(sa.text("DELETE FROM setting WHERE key LIKE :p"), {"p": LAST_OK_PREFIX + "%"})


def _split_error(text: str, known: set[str]) -> tuple[str, str]:
    """'<source>: <message>' -> (source, message), preferring the longest known source name."""
    for name in sorted(known, key=len, reverse=True):
        if text.startswith(name + ": "):
            return name, text[len(name) + 2 :]
    name, _, message = text.partition(": ")
    return name, message


def _json_list(value) -> list:
    import json

    if not value:
        return []
    data = json.loads(value) if isinstance(value, str) else value
    return data if isinstance(data, list) else []


def downgrade() -> None:
    with op.batch_alter_table("scansource", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_scansource_source"))
        batch_op.drop_index(batch_op.f("ix_scansource_scan_id"))
    op.drop_table("scansource")
