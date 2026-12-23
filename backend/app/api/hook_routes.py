"""Start a scan from outside, for example after a deployment (issue #91).

The hook has its own token, separate from the login and from the read-only API tokens: whoever
holds it can start a scan and nothing else, not even read the result. ``AuthMiddleware`` lets
the path through without a session or CSRF header, since no cookie is involved here."""

from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.auth import HOOK_PATH
from app.config import ConfigError, settings
from app.core.pipeline import scan_running
from app.tokens import bearer

MIN_TOKEN_LENGTH = 32
MIN_SECONDS = 60  # between two scans started by the hook

router = APIRouter()
_lock = threading.Lock()
_last_start: float | None = None


class HookResult(BaseModel):
    status: Literal["started", "already_running"]


def check_hook_token() -> None:
    """Refuse to start with a token that is short enough to guess."""
    token = settings.scan_hook_token
    if token and len(token) < MIN_TOKEN_LENGTH:
        raise RuntimeError(
            f"LABDEX_SCAN_HOOK_TOKEN needs at least {MIN_TOKEN_LENGTH} characters, "
            "for example from: openssl rand -hex 32"
        )


def _is_hook_token(token: str) -> bool:
    given, expected = (
        hashlib.sha256(t.encode()).digest() for t in (token, settings.scan_hook_token or "")
    )
    return hmac.compare_digest(given, expected)


@router.post(
    HOOK_PATH,
    status_code=202,
    responses={200: {"model": HookResult, "description": "A scan is already running"}},
)
def scan_hook(request: Request, response: Response) -> HookResult:
    """Start a scan in the background with LABDEX_SCAN_HOOK_TOKEN. Does not wait for it."""
    global _last_start
    if not settings.scan_hook_token:
        raise HTTPException(404, "The scan hook is off, set LABDEX_SCAN_HOOK_TOKEN")
    token = bearer(request)
    if token is None or not _is_hook_token(token):
        raise HTTPException(401, "Wrong or missing hook token")
    try:
        settings.load_sources()
    except ConfigError:
        # Whoever holds the hook token is not told what is in config.yaml.
        raise HTTPException(400, "config.yaml has an error, see the sources page") from None
    with _lock:  # two calls at once must not both start a scan
        if scan_running():
            response.status_code = 200
            return HookResult(status="already_running")
        now = time.monotonic()
        if _last_start is not None and now - _last_start < MIN_SECONDS:
            wait = math.ceil(MIN_SECONDS - (now - _last_start))
            raise HTTPException(
                429,
                f"The hook started a scan less than {MIN_SECONDS} seconds ago",
                headers={"Retry-After": str(wait)},
            )
        request.app.state.schedule.run_now()
        _last_start = now
    return HookResult(status="started")
