from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from app.api.backup_routes import router as backup_router
from app.api.config_routes import router as config_router
from app.api.device_routes import router as device_router
from app.api.hook_routes import check_hook_token
from app.api.hook_routes import router as hook_router
from app.api.mcp_routes import router as mcp_router
from app.api.metrics_routes import router as metrics_router
from app.api.routes import router
from app.auth import AuthMiddleware, startup_warnings
from app.auth import router as auth_router
from app.config import ConfigError, settings
from app.core.pipeline import ScanRunning, run_pipeline
from app.core.scan.run import drop_interrupted_scans
from app.core.schedule import Schedule
from app.db import DataDirError, get_engine, init_db
from app.tokens import check_env_token
from app.tokens import router as tokens_router
from app.version import VERSION

log = logging.getLogger("labdex")


def scheduled_scan() -> None:
    try:
        sources = settings.load_sources()
    except ConfigError as exc:
        log.error("Scheduled scan skipped: %s", exc)
        return
    with Session(get_engine()) as session:
        try:
            scan = run_pipeline(session, sources)
        except ConfigError as exc:
            log.error("Scan skipped: %s", exc)
            return
        except ScanRunning:
            log.info("Scheduled scan skipped: another scan is still running")
            return
        log.info("Scan %s finished: %s", scan.id, scan.status)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.auth == "password" and not (settings.password_hash or settings.password):
        # Fail closed: a login mode without a password must not start unprotected.
        raise RuntimeError("LABDEX_AUTH=password needs LABDEX_PASSWORD_HASH or LABDEX_PASSWORD")
    check_env_token()
    check_hook_token()
    startup_warnings()
    try:
        init_db()
    except DataDirError as e:
        log.error("%s", e)
        raise  # the message is also the last line of the traceback
    schedule = Schedule(scheduled_scan, settings.scan_interval_hours)
    app.state.schedule = schedule
    with Session(get_engine()) as session:
        drop_interrupted_scans(session)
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
    docs_url=None,  # served below, with the CSRF header the API needs for writes
    redoc_url=None,
    openapi_url="/api/openapi.json",
)
app.add_middleware(AuthMiddleware)

# Swagger UI's "Try it out" must send the same header as the UI, or every write gets a 403.
_CSRF_INTERCEPTOR = (
    "requestInterceptor: (req) => { req.headers['X-Labdex-CSRF'] = '1'; return req; },\n"
)


@app.get("/api/docs", include_in_schema=False)
def api_docs() -> HTMLResponse:
    page = get_swagger_ui_html(openapi_url=app.openapi_url, title="Labdex API")
    html = page.body.decode().replace(
        "SwaggerUIBundle({", "SwaggerUIBundle({" + _CSRF_INTERCEPTOR, 1
    )
    return HTMLResponse(html)


app.include_router(auth_router)
app.include_router(tokens_router)
app.include_router(config_router)
app.include_router(hook_router)
app.include_router(backup_router)
app.include_router(device_router)
app.include_router(router)
app.include_router(metrics_router)  # these two before the UI, which answers every other path
app.include_router(mcp_router)

static_dir = settings.static_dir or Path(__file__).resolve().parents[2] / "frontend" / "build"
if static_dir.is_dir():
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
