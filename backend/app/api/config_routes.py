"""Edit config.yaml from the web UI (issue #119). See app/core/config_edit.py."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api import schemas
from app.config import ConfigError, expand_env, settings
from app.core.config_edit import SCHEMA, ConfigFile, Conflict, EditError, SourceIn, ssh_key
from app.core.scan.sources import test_source

router = APIRouter(prefix="/api/config")


class SourceChange(SourceIn):
    version: str


class SectionChange(BaseModel):
    version: str
    value: dict[str, Any] | None = None


class SourceTest(SourceIn):
    original: str | None = None


def _editable() -> None:
    if not settings.config_editable:
        raise HTTPException(
            403,
            "Editing config.yaml in the UI needs a login (LABDEX_AUTH) or LABDEX_CONFIG_EDIT=true",
        )


def _load() -> ConfigFile:
    try:
        return ConfigFile(settings)
    except ConfigError as exc:
        raise HTTPException(400, str(exc)) from None


def _save(cfg: ConfigFile, version: str) -> dict[str, Any]:
    try:
        cfg.save(version)
    except Conflict:
        raise HTTPException(
            409, "config.yaml was changed on disk since this page loaded it. Reload and try again."
        ) from None
    except EditError as exc:
        raise HTTPException(422, str(exc)) from None
    except OSError as exc:
        raise HTTPException(
            500, f"{settings.config_file}: cannot be written ({exc.strerror or exc})"
        ) from None
    return _view()


def _view() -> dict[str, Any]:
    cfg = _load()
    return {**cfg.view(), "editable": settings.config_editable, "auth": settings.auth}


@router.get("")
def get_config() -> dict[str, Any]:
    """config.yaml for the settings forms. Secrets only as set / not set."""
    if settings.demo:
        return {"editable": False, "demo": True, "sources": [], "export": {}, "rack": {}}
    if not settings.config_editable:
        # Hosts, user names and e-mail addresses only for those who may edit them.
        return {
            "editable": False,
            "demo": False,
            "auth": settings.auth,
            "version": _load().version,
            "sources": [],
            "export": {},
            "rack": {},
        }
    return _view()


@router.get("/schema")
def get_schema() -> dict[str, Any]:
    return {t: [f.model_dump() for f in fields] for t, fields in SCHEMA.items()}


@router.put("/sources/{name}")
def put_source(name: str, body: SourceChange) -> dict[str, Any]:
    """Save a source. ``name`` is the current name (renames allowed); ``_new`` adds one."""
    _editable()
    cfg = _load()
    try:
        cfg.put_source(None if name == "_new" else name, body)
    except EditError as exc:
        raise HTTPException(422, str(exc)) from None
    return _save(cfg, body.version)


@router.delete("/sources/{name}")
def delete_source(name: str, version: str) -> dict[str, Any]:
    _editable()
    cfg = _load()
    try:
        cfg.delete_source(name)
    except EditError as exc:
        raise HTTPException(404, str(exc)) from None
    return _save(cfg, version)


@router.put("/{section}")
def put_section(section: str, body: SectionChange) -> dict[str, Any]:
    if section not in ("export", "rack"):
        raise HTTPException(404, "Unknown section")
    _editable()
    cfg = _load()
    try:
        cfg.put_section(section, body.value)  # type: ignore[arg-type]
    except EditError as exc:
        raise HTTPException(422, str(exc)) from None
    return _save(cfg, body.version)


@router.post("/test", response_model=schemas.SourceTest)
def test_unsaved(body: SourceTest) -> dict[str, Any]:
    """Test a source as it is in the form, before saving. Stored secrets are filled in."""
    _editable()
    cfg = _load()
    try:
        source = cfg.merged_source(body.original, body)
    except EditError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        source.options = expand_env(source.options, f"source {source.name}")
    except ConfigError as exc:
        raise HTTPException(422, str(exc)) from None
    if source.type == "linux":
        # A draft test must not decide lasting SSH trust: it records host keys in a copy.
        with tempfile.TemporaryDirectory() as tmp:
            known = Path(
                source.options.get("known_hosts_file") or settings.data_dir / "ssh" / "known_hosts"
            )
            trial = Path(tmp) / "known_hosts"
            if known.is_file():
                shutil.copyfile(known, trial)
            source.options = {**source.options, "known_hosts_file": str(trial)}
            return test_source(source)
    return test_source(source)


@router.get("/ssh-key")
def get_ssh_key() -> dict[str, Any]:
    _editable()
    return ssh_key(settings.data_dir, create=False)


@router.post("/ssh-key")
def create_ssh_key() -> dict[str, Any]:
    """Create data/ssh/id_ed25519 if it does not exist yet. Returns the public key only."""
    _editable()
    return ssh_key(settings.data_dir, create=True)
