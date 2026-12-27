"""The options each source type understands, declared once per collector (#133).

A collector names its model in `Options`. The same model checks config.yaml when it is
loaded, builds the form of the config editor (#119) and says which options are secret.
Metadata for the form goes in `json_schema_extra`:

- ``secret``: write-only in the UI, may be written as ``${VAR}`` in config.yaml
- ``placeholder``: example shown in an empty field
- ``suggest``: value the form starts with (not a default when config.yaml leaves it out)
- ``required``: the form asks for it even though the collector has a fallback
- ``ui``: False for options only config.yaml may set (they name files Labdex reads or writes)
"""

from __future__ import annotations

import types
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.config import SourceConfig

FieldKind = Literal["text", "secret", "bool", "int", "map"]


class SourceOptions(BaseModel):
    """Base for option models. An unknown key is an error, so a typo does not go unnoticed."""

    model_config = ConfigDict(extra="forbid")


def secret(**extra: Any) -> Any:
    """A required secret option."""
    return Field(json_schema_extra={"secret": True, **extra})


def optional_secret(**extra: Any) -> Any:
    return Field(None, json_schema_extra={"secret": True, **extra})


def opt(default: Any = ..., **extra: Any) -> Any:
    return Field(default, json_schema_extra=extra or None)


class UrlAuthOptions(SourceOptions):
    """A web API with optional basic auth."""

    url: str = opt(placeholder="http://10.0.10.21:8080")
    username: str | None = None
    password: str | None = optional_secret()
    verify_ssl: bool = True


def option_errors(exc: ValidationError) -> str:
    """Where and what, never the value: it may be a password."""
    parts = []
    for e in exc.errors():
        where = ".".join(["options", *map(str, e["loc"])])
        msg = "not a known option" if e["type"] == "extra_forbidden" else e["msg"]
        parts.append(f"{where}: {msg}")
    return ", ".join(parts)


class OptionsError(ValueError):
    """A source's options do not fit its type. The message names fields, never values."""


def parse(model: type[SourceOptions], source: SourceConfig) -> Any:
    try:
        return model.model_validate(source.options)
    except ValidationError as exc:
        raise OptionsError(option_errors(exc)) from None


def _kind(annotation: Any, extra: dict[str, Any]) -> FieldKind:
    if extra.get("secret"):
        return "secret"
    if get_origin(annotation) in (Union, types.UnionType):
        annotation = next(a for a in get_args(annotation) if a is not type(None))
    if annotation is bool:
        return "bool"
    if annotation is int:
        return "int"
    if annotation is dict or get_origin(annotation) is dict:
        return "map"
    return "text"


def form_fields(model: type[SourceOptions]) -> list[dict[str, Any]]:
    """The fields of the config editor's form, in declaration order."""
    fields = []
    for key, info in model.model_fields.items():
        extra = info.json_schema_extra if isinstance(info.json_schema_extra, dict) else {}
        if extra.get("ui") is False:
            continue
        required = info.is_required() or bool(extra.get("required"))
        default = extra.get("suggest", None if required else info.default)
        fields.append(
            {
                "key": key,
                "kind": _kind(info.annotation, extra),
                "required": required,
                "default": default,
                "placeholder": extra.get("placeholder", ""),
            }
        )
    return fields


def ui_keys(model: type[SourceOptions]) -> set[str]:
    return {f["key"] for f in form_fields(model)}


def secret_keys(model: type[SourceOptions]) -> set[str]:
    return {
        k
        for k, info in model.model_fields.items()
        if isinstance(info.json_schema_extra, dict) and info.json_schema_extra.get("secret")
    }
