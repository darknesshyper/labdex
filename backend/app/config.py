"""Settings from environment variables plus an optional YAML file listing sources."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.kinds import Kind


class ConfigError(ValueError):
    """config.yaml cannot be used. The message says where and why, without option values."""


def _fields(exc: ValidationError) -> str:
    # Only where and what, never the input value: it may be a password.
    return ", ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


_ENV_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
# Variables meant for sources. The web UI may only reference these (#119).
SECRET_ENV_PREFIX = "LABDEX_SECRET_"


# Option names that hold a secret, whatever the source type (also in hand-written entries).
SECRET_OPTION = re.compile(r"pass|secret|token_value|api_?key|token$", re.IGNORECASE)


def expand_env(
    options: dict[str, Any], where: str, prefix: str = "options.", also: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Replace secret option values written as ${VAR} with that environment variable (#119).

    Only secret options are expanded: a variable in a plain option would end up in the
    database and the UI. Labdex's own LABDEX_* variables (the login password among them) are
    never handed to a source, except LABDEX_SECRET_*, which exist for this. `also` names more
    keys that hold a secret; `prefix` is where the keys sit, for the messages."""
    out = {}
    for key, value in options.items():
        m = _ENV_REF.match(value) if isinstance(value, str) else None
        if m:
            var = m.group(1)
            if not SECRET_OPTION.search(str(key)) and key not in also:
                raise ConfigError(
                    f"{where}: {prefix}{key}: ${{...}} is only allowed in password and token options"
                )
            if var.upper().startswith("LABDEX_") and not var.startswith(SECRET_ENV_PREFIX):
                raise ConfigError(
                    f"{where}: {prefix}{key}: LABDEX_* variables cannot be used in a source"
                    f" (except {SECRET_ENV_PREFIX}*)"
                )
            if var not in os.environ:
                raise ConfigError(f"{where}: {prefix}{key}: environment variable {var} is not set")
            value = os.environ[var]
        out[key] = value
    return out


def check_options(source: SourceConfig, where: str) -> None:
    """The source type exists and its options fit the collector's model (#133)."""
    from app.collectors import REGISTRY
    from app.collectors.options import OptionsError, parse

    collector = REGISTRY.get(source.type)
    if collector is None:
        known = ", ".join(sorted(t for t in REGISTRY if t != "demo"))
        raise ConfigError(f"{where} ({source.name}): type: unknown, use one of {known}")
    try:
        parse(collector.Options, source)
    except OptionsError as exc:
        raise ConfigError(f"{where} ({source.name}): {exc}") from None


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


class RackConfig(BaseModel):
    """Your rack, for the Rackula export (issue #15)."""

    height: int = Field(42, ge=1, le=100)


def _complete_address(value: str) -> str:
    try:
        parts = urlsplit(value)
        if parts.scheme in ("http", "https") and parts.hostname and parts.port != 0:
            return value
    except ValueError:  # its message can hold a part of the address, which may be a secret
        pass
    raise ValueError("expected a complete http:// or https:// address")


HttpAddress = Annotated[str, AfterValidator(_complete_address)]


class NotifyTarget(BaseModel):
    """Where a message about changes goes after a scan (issue #62)."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["ntfy", "gotify", "discord", "slack", "webhook"]
    name: str | None = None
    # With the ntfy topic; for Discord and Slack the address is the secret itself.
    url: HttpAddress
    token: str | None = None  # ntfy access token, Gotify app token, Bearer token of a webhook
    verify_ssl: bool = True
    events: list[Literal["changes", "security"]] = Field(["changes", "security"], min_length=1)
    kinds: list[Kind] = Field(default_factory=list)  # empty: every kind
    min_severity: Literal["low", "medium", "high"] = "low"  # of security hints

    @model_validator(mode="after")
    def _needs_token(self) -> NotifyTarget:
        if self.type == "gotify" and not self.token:
            raise ValueError("gotify needs the token of an application")
        return self

    @property
    def label(self) -> str:
        return self.name or self.type


class NotifyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Address of Labdex itself, for the links in messages.
    link: HttpAddress | None = None
    targets: list[NotifyTarget] = Field(default_factory=list)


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

    # Edit config.yaml from the web UI without login (issue #119). With login it is always on.
    config_edit: bool = False

    # Serve /metrics for Prometheus (issue #92). With a login it needs an API token.
    metrics: bool = False

    # Serve /mcp for AI assistants (issue #233). Always needs an API token.
    mcp: bool = False

    # Login (see app/auth.py): none, password or proxy (forward-auth header).
    auth: Literal["none", "password", "proxy"] = "none"
    password_hash: str | None = None
    password: str | None = None
    auth_proxy_header: str = "Remote-User"
    auth_trusted_proxies: str = ""  # comma-separated IPs/CIDRs allowed to set the header
    api_token: str | None = None  # a read-only API token (app/tokens.py), besides those in the UI
    scan_hook_token: str | None = None  # starts a scan (app/api/hook_routes.py), nothing else
    secure_cookies: bool = False  # set when TLS ends at a proxy and Labdex sees plain http
    # Host names Labdex answers to (comma-separated, `*.example.com` allowed). Empty: any.
    # Setting it stops DNS rebinding from a web page opened in a browser on your network.
    allowed_hosts: str = ""

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'labdex.db'}"

    def raw_config(self) -> dict[str, Any]:
        if not self.config_file.exists():
            return {}
        try:
            text = self.config_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            reason = getattr(exc, "strerror", None) or exc.__class__.__name__
            raise ConfigError(f"{self.config_file}: cannot be read ({reason})") from None
        try:
            raw = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
            problem = getattr(exc, "problem", None) or str(exc)
            raise ConfigError(f"{self.config_file}: {problem}{where}") from None
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ConfigError(f"{self.config_file}: expected keys like 'sources:' at the top level")
        return raw

    def load_sources(self) -> list[SourceConfig]:
        if self.demo:
            return [SourceConfig(name="demo", type="demo")]
        entries = self.raw_config().get("sources")
        if entries is None:
            entries = []
        if not isinstance(entries, list):
            raise ConfigError(
                f"{self.config_file}: 'sources' must be a list (entries start with -)"
            )
        sources = []
        for i, entry in enumerate(entries, 1):
            try:
                ok = isinstance(entry, dict) and all(isinstance(k, str) for k in entry)
                sources.append(SourceConfig(**entry) if ok else None)
            except ValidationError as exc:
                raise ConfigError(f"{self.config_file}: source {i}: {_fields(exc)}") from None
            if sources[-1] is None:
                raise ConfigError(
                    f"{self.config_file}: source {i} must be a mapping with name and type (text keys)"
                )
            where = f"{self.config_file}: source {i}"
            sources[-1].options = expand_env(sources[-1].options, where)
            check_options(sources[-1], where)
        names = [s.name for s in sources]
        if dupes := sorted({n for n in names if names.count(n) > 1}):
            raise ConfigError(
                f"{self.config_file}: source names must be unique: {', '.join(dupes)}"
            )
        return sources

    def load_export(self) -> ExportConfig | None:
        raw = self.raw_config().get("export")
        try:
            return ExportConfig(**raw) if raw else None
        except TypeError:
            raise ConfigError(f"{self.config_file}: 'export' must be a mapping") from None
        except ValidationError as exc:
            raise ConfigError(f"{self.config_file}: export: {_fields(exc)}") from None

    def load_rack(self) -> RackConfig:
        raw = self.raw_config().get("rack")
        try:
            return RackConfig(**raw) if raw else RackConfig()
        except TypeError:
            raise ConfigError(f"{self.config_file}: 'rack' must be a mapping") from None
        except ValidationError as exc:
            raise ConfigError(f"{self.config_file}: rack: {_fields(exc)}") from None

    def load_notify(self) -> NotifyConfig | None:
        raw = None if self.demo else self.raw_config().get("notify")
        if raw is None:
            return None
        where = f"{self.config_file}: notify"
        if not isinstance(raw, dict) or not isinstance(raw.get("targets"), list | None):
            raise ConfigError(f"{where}: expected 'targets:' with a list (entries start with -)")
        targets = [
            expand_env(t, where, f"targets.{i}.", also=("url",)) if isinstance(t, dict) else t
            for i, t in enumerate(raw.get("targets") or [])
        ]
        try:
            return NotifyConfig.model_validate({**raw, "targets": targets})
        except ValidationError as exc:
            raise ConfigError(f"{where}: {_fields(exc)}") from None

    @property
    def config_editable(self) -> bool:
        return not self.demo and (self.auth != "none" or self.config_edit)

    def config_status(self) -> dict[str, Any]:
        """What the first-run screen needs to know (issue #74). No option values."""
        info: dict[str, Any] = {
            "config_file": str(self.config_file),
            "editable": self.config_editable,
            "error": None,
            "sources": 0,
        }
        if self.demo:
            return {**info, "state": "demo", "sources": 1}
        if not self.config_file.exists():
            return {**info, "state": "missing"}
        try:
            count = len(self.load_sources())
        except ConfigError as exc:
            return {**info, "state": "invalid", "error": str(exc)}
        return {**info, "state": "ok" if count else "empty", "sources": count}


settings = Settings()
