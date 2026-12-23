"""GET /metrics for Prometheus (issue #92). Off unless LABDEX_METRICS is set."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlmodel import Session

from app.config import settings
from app.core.metrics import CONTENT_TYPE, render_metrics
from app.db import get_session

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def metrics(session: Annotated[Session, Depends(get_session)]) -> Response:
    if not settings.metrics:
        raise HTTPException(404, "Metrics are off, set LABDEX_METRICS=1")
    text = render_metrics(session, settings.data_dir / "labdex.db")
    return Response(text, headers={"Content-Type": CONTENT_TYPE})
