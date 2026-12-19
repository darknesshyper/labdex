from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from app.api.routes import router
from app.auth import AuthMiddleware, startup_warnings
from app.auth import router as auth_router
from app.config import ConfigError, settings
from app.core.export import export_after_scan
from app.core.retention import prune_scans
from app.core.scan import run_scan
from app.core.schedule import Schedule
from app.db import DataDirError, get_engine, init_db
from app.version import VERSION

log = logging.getLogger("labdex")


def scheduled_scan() -> None:
    try:
        sources = settings.load_sources()
    except ConfigError as exc:
        log.error("Scheduled scan skipped: %s", exc)
        return
    with Session(get_engine()) as session:
        scan = run_scan(session, sources)
        log.info("Scan %s finished: %s", scan.id, scan.status)
        export_after_scan(session, settings.load_export)
        prune_scans(session, settings.keep_scans_days, settings.keep_scans_min)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.auth == "password" and not (settings.password_hash or settings.password):
        # Fail closed: a login mode without a password must not start unprotected.
        raise RuntimeError("LABDEX_AUTH=password needs LABDEX_PASSWORD_HASH or LABDEX_PASSWORD")
    startup_warnings()
    try:
        init_db()
    except DataDirError as e:
        log.error("%s", e)
        raise  # the message is also the last line of the traceback
    schedule = Schedule(scheduled_scan, settings.scan_interval_hours)
    app.state.schedule = schedule
    with Session(get_engine()) as session:
        schedule.start(session)
    if settings.demo:
        scheduled_scan()
    yield
    schedule.stop()


# API docs live under /api/ so the login covers them.
app = FastAPI(
    title="Labdex",
    version=VERSION,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)
app.add_middleware(AuthMiddleware)
app.include_router(auth_router)
app.include_router(router)

static_dir = settings.static_dir or Path(__file__).resolve().parents[2] / "frontend" / "build"
if static_dir.is_dir():
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
