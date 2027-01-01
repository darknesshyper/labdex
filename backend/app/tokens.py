"""Read-only API tokens for scripts and tools such as Home Assistant (issue #63).

A client sends ``Authorization: Bearer <token>``. Tokens are made on the sources page and stored
as a SHA-256 hash, or one is set with LABDEX_API_TOKEN. A plain hash is enough: tokens are long
and random, so there is nothing to guess. What a token may do is decided in ``AuthMiddleware``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import update
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from app.api import schemas
from app.config import settings
from app.db import get_engine, get_session
from app.models import ApiToken, now

log = logging.getLogger(__name__)

PREFIX = "labdex_"
MIN_ENV_LENGTH = 32
# The last use is only written this often, so polling does not write to the database each time.
TOUCH_EVERY = timedelta(minutes=1)
# The login itself and config.yaml (hosts, user names) are for people, not for scripts.
FORBIDDEN_PATHS = ("/api/auth", "/api/config")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_env_token() -> None:
    """Refuse to start with a token that is short enough to guess."""
    token = settings.api_token
    if not token:
        return
    if len(token) < MIN_ENV_LENGTH:
        raise RuntimeError(
            f"LABDEX_API_TOKEN needs at least {MIN_ENV_LENGTH} characters, "
            "for example from: openssl rand -hex 32"
        )
    if settings.auth == "none" and not settings.mcp:
        log.warning("LABDEX_API_TOKEN has no effect with LABDEX_AUTH=none: everyone can read")


def bearer(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() or None if scheme.lower() == "bearer" else None


def may_read(path: str) -> bool:
    return not any(path == p or path.startswith(p + "/") for p in FORBIDDEN_PATHS)


def is_valid(token: str) -> bool:
    digest = _hash(token)
    if settings.api_token and hmac.compare_digest(digest, _hash(settings.api_token)):
        return True
    with Session(get_engine()) as session:
        row = session.exec(select(ApiToken).where(ApiToken.token_hash == digest)).first()
        if row is None:
            return False
        used, at = row.last_used_at, now()
        if used is None or at - used >= TOUCH_EVERY:
            try:
                session.execute(
                    update(ApiToken).where(ApiToken.id == row.id).values(last_used_at=at)
                )
                session.commit()
            except OperationalError:  # locked by a scan: the request matters more than the time
                log.debug("Could not store the last use of an API token", exc_info=True)
        return True


# --- Routes ---------------------------------------------------------------------------------


def _needs_login() -> None:
    if settings.auth == "none":
        # A token made while everyone has access would still work once a login is set up.
        raise HTTPException(403, "API tokens need a login (LABDEX_AUTH)")


router = APIRouter(prefix="/api/auth/tokens", dependencies=[Depends(_needs_login)])
SessionDep = Annotated[Session, Depends(get_session)]


class TokenIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


@router.get("", response_model=schemas.ApiTokens)
def list_tokens(session: SessionDep) -> dict[str, Any]:
    rows = session.exec(select(ApiToken).order_by(ApiToken.id))
    return {"env": bool(settings.api_token), "tokens": [r.model_dump() for r in rows]}


@router.post("", response_model=schemas.NewApiToken, status_code=201)
def create_token(body: TokenIn, session: SessionDep) -> dict[str, Any]:
    """Make a token. This answer is the only place that ever shows it."""
    token = PREFIX + secrets.token_urlsafe(32)
    row = ApiToken(name=body.name, token_hash=_hash(token))
    session.add(row)
    session.commit()
    session.refresh(row)
    return {**row.model_dump(), "token": token}


@router.delete("/{token_id}")
def revoke_token(
    token_id: Annotated[int, Path(ge=1, le=2**63 - 1)], session: SessionDep
) -> dict[str, bool]:
    row = session.get(ApiToken, token_id)
    if row is None:
        raise HTTPException(404, "No such token")
    session.delete(row)
    session.commit()
    return {"ok": True}
