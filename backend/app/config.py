"""Settings from environment variables plus an optional YAML file listing sources."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourceConfig(BaseModel):
    """One data source, e.g. a Proxmox cluster or a Docker host."""

    name: str
    type: str
    enabled: bool = True
    options: dict[str, Any] = Field(default_factory=dict)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LABDEX_")

    data_dir: Path = Path("data")
    config_file: Path = Path("config.yaml")
    demo: bool = False
    scan_interval_hours: float = 24.0
    static_dir: Path | None = None

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'labdex.db'}"

    def load_sources(self) -> list[SourceConfig]:
        if self.demo:
            return [SourceConfig(name="demo", type="demo")]
        if not self.config_file.exists():
            return []
        raw = yaml.safe_load(self.config_file.read_text()) or {}
        return [SourceConfig(**s) for s in raw.get("sources", [])]


settings = Settings()
