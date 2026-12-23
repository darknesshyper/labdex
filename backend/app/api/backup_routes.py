"""Download and restore a backup of Labdex's own data (issue #93). See app/core/data_backup.py."""

from __future__ import annotations

import logging
import sqlite3
import tempfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import IO, Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from app.api import schemas
from app.config import settings
from app.core.data_backup import MAX_UPLOAD, BackupError, restore_backup, write_backup
from app.core.pipeline import ScanRunning, no_scan
from app.db import get_engine

log = logging.getLogger("labdex.backup")
router = APIRouter(prefix="/api/backup")


def _chunks(file: IO[bytes]) -> Iterator[bytes]:
    with file:
        while chunk := file.read(1024 * 1024):
            yield chunk


@router.get(
    "",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_backup(request: Request) -> StreamingResponse:
    """The database and, for those who may edit it, config.yaml with its secrets masked.

    With an API token the backup has no config.yaml, like the rest of the API."""
    by_token = getattr(request.state, "api_token", False)
    # Without a name in the folder, so nothing is left behind when a download is cut off.
    file = tempfile.TemporaryFile(dir=settings.data_dir)  # noqa: SIM115 - closed by _chunks
    try:
        write_backup(file, settings, include_config=settings.config_editable and not by_token)
        size = file.tell()
        file.seek(0)
    except BaseException:
        file.close()
        raise
    return StreamingResponse(
        _chunks(file),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="labdex-backup-{date.today()}.zip"',
            "Content-Length": str(size),
        },
    )


@router.post(
    "/restore",
    response_model=schemas.RestoreResult,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def restore(request: Request) -> dict[str, Any]:
    """Replace the database with the one from a backup. The ZIP file is the request body."""
    if not settings.config_editable:
        raise HTTPException(
            403, "Restoring a backup needs a login (LABDEX_AUTH) or LABDEX_CONFIG_EDIT=true"
        )
    try:
        with tempfile.TemporaryDirectory(prefix="upload-", dir=settings.data_dir) as tmp:
            archive = Path(tmp) / "backup.zip"
            size = 0
            with archive.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "The file is too large for a Labdex backup")
                    await run_in_threadpool(f.write, chunk)
            return await run_in_threadpool(_restore, archive, request.app.state.schedule)
    except (OSError, sqlite3.Error) as exc:
        log.exception("Restoring a backup failed")
        reason = getattr(exc, "strerror", None) or str(exc)
        raise HTTPException(500, f"The backup could not be restored: {reason}") from None


def _restore(archive: Path, schedule: Any) -> dict[str, Any]:
    try:
        with no_scan():
            result = restore_backup(archive, settings)
            with Session(get_engine()) as session:
                schedule.reload(session)  # the scan interval is part of the backup
    except ScanRunning as exc:
        raise HTTPException(409, str(exc)) from None
    except BackupError as exc:
        raise HTTPException(422, str(exc)) from None
    return result
