from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from app.api.routes import router
from app.config import settings
from app.core.scan import run_scan
from app.db import get_engine, init_db

log = logging.getLogger("labdex")


def scheduled_scan() -> None:
    with Session(get_engine()) as session:
        scan = run_scan(session, settings.load_sources())
        log.info("Scan %s finished: %s", scan.id, scan.status)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler = BackgroundScheduler()
    if settings.scan_interval_hours > 0:
        scheduler.add_job(scheduled_scan, "interval", hours=settings.scan_interval_hours)
        scheduler.start()
    if settings.demo:
        scheduled_scan()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(title="Labdex", version="0.1.0", lifespan=lifespan)
app.include_router(router)

static_dir = settings.static_dir or Path(__file__).resolve().parents[2] / "frontend" / "build"
if static_dir.is_dir():
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
