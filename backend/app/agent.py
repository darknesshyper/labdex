"""Serves the Compose files of a Docker host to Labdex on another machine (#110).

The Docker API only says where a Compose file is, not what is in it. This small app runs from
the Labdex image next to the socket proxy, with the Compose folders mounted read-only under
/hostfs. It answers one question: the masked content of one Compose file. It lists nothing,
writes nothing, and secrets are masked before anything leaves the host.

uvicorn app.agent:serve --factory --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
from typing import Any

import yaml
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.compose_files import OutsideMount, map_path, read_compose_file

MIN_TOKEN_LENGTH = 32
# What Compose allows at the top of a file, besides extensions (`x-...`).
_SECTIONS = {
    "name",
    "version",
    "include",
    "services",
    "networks",
    "volumes",
    "configs",
    "secrets",
    "models",
}


class AgentSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LABDEX_AGENT_")

    token: str | None = None
    # Folders are mounted here under their own path: /srv of the host is /hostfs/srv.
    root: Path = Path("/hostfs")
    # Only for paths that do not fit under root, such as Windows paths: {"C:\\Users\\you": ...}
    path_map: dict[str, str] = {}


def _is_compose(content: str) -> bool:
    keys = {str(k) for k in yaml.safe_load(content) or {}}
    return bool(keys & _SECTIONS) and all(k in _SECTIONS or k.startswith("x-") for k in keys)


def read_file(host_path: str, path_map: dict[str, str]) -> dict[str, Any]:
    """Like a file mounted into Labdex itself, but only if it is a Compose file: whoever can
    set a container label on this host decides which paths Labdex asks for."""
    refused = {"path": host_path, "content": None, "error": "not_compose"}
    if not host_path.lower().endswith((".yml", ".yaml")):
        return refused
    entry = read_compose_file(host_path, path_map)
    if entry["content"] is not None and not _is_compose(entry["content"]):
        return refused
    if entry["error"] == "not_mounted" or (
        entry["error"] == "not_found" and not _folder_exists(host_path, path_map)
    ):
        entry["error"] = "agent_not_mounted"
    return entry


def _folder_exists(host_path: str, path_map: dict[str, str]) -> bool:
    try:
        local = map_path(host_path, path_map)
    except OutsideMount:
        return False
    return local is not None and local.parent.exists()


def create_app(settings: AgentSettings) -> FastAPI:
    if len(settings.token or "") < MIN_TOKEN_LENGTH:
        raise RuntimeError(
            f"LABDEX_AGENT_TOKEN needs at least {MIN_TOKEN_LENGTH} characters, "
            "for example from: openssl rand -hex 32"
        )
    expected = hashlib.sha256(f"Bearer {settings.token}".encode()).digest()
    path_map = {"/": str(settings.root), **settings.path_map}

    def check_token(request: Request) -> None:
        given = request.headers.get("authorization", "")
        if not hmac.compare_digest(hashlib.sha256(given.encode()).digest(), expected):
            raise HTTPException(401, "Wrong or missing agent token")

    app = FastAPI(title="Labdex agent", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/api/health")  # the health check of the image asks here
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/compose-file", dependencies=[Depends(check_token)])
    def compose_file(path: str) -> dict[str, Any]:
        return read_file(path, path_map)

    return app


def serve() -> FastAPI:
    return create_app(AgentSettings())
