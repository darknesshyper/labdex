"""Settings from environment variables plus an optional YAML file listing sources."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourceConfig(BaseModel):
    """One data source, e.g. a Proxmox cluster or a Docker host."""

    name: str
    type: str
    enabled: bool = True
    options: dict[str, Any] = Field(default_factory=dict)


class ExportGit(BaseModel):
    commit: bool = False
    push: bool = False
    message: str = "Update homelab documentation"


class ExportConfig(BaseModel):
    """Markdown export written after every scan (issue #8)."""

    dir: Path | None = None
    git: ExportGit = Field(default_factory=ExportGit)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LABDEX_")

    data_dir: Path = Path("data")
    config_file: Path = Path("config.yaml")
    demo: bool = False
    scan_interval_hours: float = 24.0
    static_dir: Path | None = None
    # A runbook kept from an older complete scan gets a warning once it is this old.
    runbook_max_age_days: int = 14
    # Scans older than this are deleted unless still needed (0 keeps all). See retention.py.
    keep_scans_days: int = 180
    keep_scans_min: int = 30

    # Login (see app/auth.py): none, password or proxy (forward-auth header).
    auth: Literal["none", "password", "proxy"] = "none"
    password_hash: str | None = None
    password: str | None = None
    auth_proxy_header: str = "Remote-User"
    auth_trusted_proxies: str = ""  # comma-separated IPs/CIDRs allowed to set the header
    secure_cookies: bool = False  # set when TLS ends at a proxy and Labdex sees plain http

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'labdex.db'}"

    def _raw_config(self) -> dict[str, Any]:
        if not self.config_file.exists():
            return {}
        return yaml.safe_load(self.config_file.read_text()) or {}

    def load_sources(self) -> list[SourceConfig]:
        if self.demo:
            return [SourceConfig(name="demo", type="demo")]
        return [SourceConfig(**s) for s in self._raw_config().get("sources", [])]

    def load_export(self) -> ExportConfig | None:
        raw = self._raw_config().get("export")
        return ExportConfig(**raw) if raw else None


settings = Settings()
