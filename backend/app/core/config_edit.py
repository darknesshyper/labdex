"""Edit config.yaml from the web UI (issue #119).

The file stays the single source of truth: every change is written back to it, keeping
comments and order (ruamel.yaml round-trip). Writes are atomic, keep the previous file as
``config.yaml.bak`` and are refused when the file changed on disk since the UI loaded it.

Secrets (passwords, tokens) are write-only: they are never returned, only whether they are
set. A value like ``${ADGUARD_PASSWORD}`` is kept as written and read from the environment
at scan time (see ``expand_env`` in app.config).
"""

from __future__ import annotations

import copy
import hashlib
import io
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from app.config import (
    SECRET_ENV_PREFIX,
    SECRET_OPTION,
    ConfigError,
    ExportConfig,
    RackConfig,
    Settings,
    SourceConfig,
)
from app.core.masking import mask_url_credentials

FieldKind = Literal["text", "secret", "bool", "int", "map"]


class FieldSpec(BaseModel):
    key: str
    kind: FieldKind = "text"
    required: bool = False
    default: Any = None
    placeholder: str = ""


def _f(key: str, kind: FieldKind = "text", **kw: Any) -> FieldSpec:
    return FieldSpec(key=key, kind=kind, **kw)


_URL_AUTH = [_f("username"), _f("password", "secret"), _f("verify_ssl", "bool", default=True)]

# The options each source type understands. The UI builds its forms from this; labels and
# help texts live in the UI translations (config.field.<key>, config.type.<type>).
SCHEMA: dict[str, list[FieldSpec]] = {
    "proxmox": [
        _f("host", required=True, placeholder="10.0.10.5"),
        _f("user", required=True, default="labdex@pve"),
        _f("token_name", required=True, default="labdex"),
        _f("token_value", "secret", required=True),
        _f("verify_ssl", "bool", default=True),
    ],
    "docker": [
        _f("url", required=True, placeholder="tcp://10.0.10.21:2375"),
        _f("address", placeholder="10.0.10.21"),
        _f("path_map", "map"),
    ],
    "linux": [
        _f("host", required=True, placeholder="10.0.10.30"),
        _f("user", required=True, default="labdex"),
        _f("key_file", default="/data/ssh/id_ed25519"),
        _f("port", "int", default=22),
        _f("address"),
        _f("trust_on_first_use", "bool", default=True),
        _f("include_all_services", "bool", default=False),
        _f("sudo_ss", "bool", default=False),
    ],
    "traefik": [_f("url", required=True, placeholder="http://10.0.10.21:8080"), *_URL_AUTH],
    "nginx_proxy_manager": [
        _f("url", required=True, placeholder="http://10.0.10.21:81"),
        _f("email", required=True),
        _f("password", "secret", required=True),
        _f("verify_ssl", "bool", default=True),
    ],
    "caddy": [_f("url", required=True, placeholder="http://10.0.10.21:2019"), *_URL_AUTH],
    "adguard_home": [_f("url", required=True, placeholder="http://10.0.10.2:3000"), *_URL_AUTH],
    "pihole": [
        _f("url", required=True, placeholder="http://10.0.10.3"),
        _f("password", "secret"),
        _f("verify_ssl", "bool", default=True),
    ],
}

# Options that say where a source lives. Stored secrets are only reused while these stay the
# same; otherwise a changed host would receive the old password.
ENDPOINT_KEYS = ("host", "url")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
_ENV_REF = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")


def is_secret(source_type: str, key: str) -> bool:
    spec = next((f for f in SCHEMA.get(source_type, []) if f.key == key), None)
    return (spec is not None and spec.kind == "secret") or bool(SECRET_OPTION.search(key))


class Conflict(Exception):
    """config.yaml changed on disk since the UI loaded it."""


class EditError(ValueError):
    """The change is not valid. The message names fields, never values."""


class SourceIn(BaseModel):
    name: str
    type: str
    enabled: bool = True
    options: dict[str, Any] = Field(default_factory=dict)
    # Secrets: a new value replaces the stored one; missing keeps it; null removes it.
    secrets: dict[str, str | None] = Field(default_factory=dict)


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096
    return y


class ConfigFile:
    """config.yaml as a round-trip document plus the version the UI must send back."""

    def __init__(self, settings: Settings):
        self.path = settings.config_file
        self.data_dir = settings.data_dir
        self.text = self.path.read_text(encoding="utf-8") if self.path.exists() else ""
        self.version = hashlib.sha256(self.text.encode()).hexdigest()[:16]
        try:
            doc = _yaml().load(self.text) if self.text.strip() else None
        except Exception as exc:  # noqa: BLE001 - ruamel raises many types
            raise ConfigError(f"{self.path}: cannot be parsed ({exc.__class__.__name__})") from None
        if doc is None:
            doc = CommentedMap()
        if not isinstance(doc, CommentedMap):
            raise ConfigError(f"{self.path}: expected keys like 'sources:' at the top level")
        self.doc = doc

    # -- reading -----------------------------------------------------------------------
    def sources(self) -> CommentedSeq:
        seq = self.doc.get("sources")
        if seq is None:
            seq = CommentedSeq()
            self.doc["sources"] = seq
        if not isinstance(seq, list):
            raise ConfigError(f"{self.path}: 'sources' must be a list (entries start with -)")
        return seq

    def find(self, name: str) -> tuple[int, CommentedMap] | None:
        for i, entry in enumerate(self.sources()):
            if isinstance(entry, dict) and entry.get("name") == name:
                return i, entry
        return None

    def view(self) -> dict[str, Any]:
        """Everything the UI shows. Secrets only as set / not set / env reference."""
        out = []
        for entry in self.sources():
            if not isinstance(entry, dict):
                continue
            stype = str(entry.get("type", ""))
            options, secrets = {}, {}
            for k, v in (entry.get("options") or {}).items():
                if is_secret(stype, str(k)):
                    env = isinstance(v, str) and bool(_ENV_REF.match(v))
                    secrets[str(k)] = {"set": v not in (None, ""), "env": v if env else None}
                else:
                    options[str(k)] = _mask_free(_plain(v))
            out.append(
                {
                    "name": entry.get("name"),
                    "type": stype,
                    "enabled": not _is_off(entry.get("enabled", True)),
                    "options": options,
                    "secrets": secrets,
                }
            )
        export = self.doc.get("export") or {}
        rack = self.doc.get("rack") or {}
        return {
            "version": self.version,
            "path": str(self.path),
            "exists": self.path.exists(),
            "sources": out,
            "export": _plain(export) if isinstance(export, dict) else {},
            "rack": _plain(rack) if isinstance(rack, dict) else {},
        }

    # -- changing ----------------------------------------------------------------------
    def put_source(self, original: str | None, data: SourceIn) -> None:
        if data.type not in SCHEMA:
            raise EditError(f"type: unknown source type '{data.type}'")
        if not _NAME.match(data.name):
            raise EditError("name: letters, digits, '.', '_' and '-' only (max 63)")
        clash = self.find(data.name)
        if clash and data.name != original:
            raise EditError(f"name: a source called '{data.name}' already exists")
        found = self.find(original) if original else None
        if original and not found:
            raise EditError(f"No source called '{original}'")

        old_opts = dict(found[1].get("options") or {}) if found else {}
        if found and found[1].get("type") != data.type:
            old_opts = {}  # a new type starts clean, secrets of another API make no sense
        specs = {f.key: f for f in SCHEMA[data.type]}
        options = CommentedMap()
        # Known fields in schema order, then hand-written extras. Extras can be kept or removed
        # here but not set or changed: options like known_hosts_file or path_map name files
        # Labdex reads or writes, so only someone who can edit config.yaml decides them.
        for key in [*specs, *[k for k in data.options if k not in specs]]:
            spec = specs.get(key)
            if spec and spec.kind == "secret" or is_secret(data.type, key):
                continue
            if key not in data.options:
                continue
            if spec is None:
                if key not in old_opts:
                    raise EditError(
                        f"options.{key}: not a known option; add it to config.yaml by hand"
                    )
                options[key] = old_opts[key]
                continue
            value = _clean(spec, key, data.options[key])
            if value is None:
                continue
            old = old_opts.get(key)
            if isinstance(old, str) and old != value and value == mask_url_credentials(old):
                value = old  # the form sent back the masked URL it was shown
            if key == "key_file" and str(value) != str(old_opts.get(key)):
                self._check_key_file(str(value))
            if key == "path_map":
                _check_path_map(value, old_opts.get(key))
            options[key] = _keep_style(old_opts.get(key), value)
        moved = [
            k
            for k in ENDPOINT_KEYS
            if k in specs and str(options.get(k) or "") != str(old_opts.get(k) or "")
        ]
        dropped = []  # stored secrets that are not sent along to a changed host or URL
        for key in sorted({*old_opts, *data.secrets}):
            if not is_secret(data.type, key):
                continue
            if key in data.secrets:
                new = data.secrets[key]
                if new is None or new == "":
                    continue  # removed
                if key not in specs:
                    # Like other extras, an unknown secret option is only kept or removed here.
                    if key not in old_opts:
                        raise EditError(
                            f"options.{key}: not a known option; add it to config.yaml by hand"
                        )
                    if moved:
                        dropped.append(key)  # not sent along to a new address either
                        continue
                    new = old_opts[key]
                ref = _ENV_REF.match(new) if isinstance(new, str) else None
                if ref and new != old_opts.get(key) and not new[2:].startswith(SECRET_ENV_PREFIX):
                    # The UI picks only variables set for this purpose, not any variable
                    # of the container; other names can still be written in config.yaml.
                    raise EditError(
                        f"options.{key}: from here only ${{{SECRET_ENV_PREFIX}...}} variables"
                    )
                options[key] = new
            elif key in old_opts and not moved:
                options[key] = old_opts[key]
            elif key in old_opts:
                dropped.append(key)
        missing = [k for k, s in specs.items() if s.required and options.get(k) in (None, "")]
        again = sorted({*dropped, *(missing if moved and found else [])})
        if again:
            # Optional passwords too: saving without them would silently change the source.
            raise EditError(
                ", ".join(
                    f"options.{k}: enter it again or remove it, {' and '.join(moved)} changed"
                    for k in again
                )
            )
        if missing:
            raise EditError(", ".join(f"options.{k}: required" for k in missing))

        if found:
            entry = found[1]
            tail = _take_tail_comment(entry)
            entry["name"] = data.name
            entry["type"] = data.type
            if data.enabled:
                entry.pop("enabled", None)
            else:
                entry["enabled"] = False
            shared = any(
                other is not entry
                and isinstance(other, dict)
                and other.get("options") is entry.get("options")
                for other in self.sources()
            )
            if not shared and isinstance(entry.get("options"), CommentedMap):
                _replace_keys(entry["options"], options)
            else:
                entry["options"] = options
            if tail:
                _put_tail_comment(entry, tail)
        else:
            entry = CommentedMap()
            entry["name"] = data.name
            entry["type"] = data.type
            if not data.enabled:
                entry["enabled"] = False
            entry["options"] = options
            seq = self.sources()
            # Comments after the last entry (commented-out examples, later sections) hang on
            # that entry in ruamel; move them below the new one so it lands above them.
            tail = _take_tail_comment(seq[-1]) if len(seq) else None
            seq.append(entry)
            if tail:
                _put_tail_comment(entry, tail)

    def _check_key_file(self, value: str) -> None:
        """A key file the UI sets must lie in the data directory (data/ssh/ by default)."""
        root = self.data_dir.resolve()
        if not Path(value).resolve().is_relative_to(root):
            raise EditError(f"options.key_file: must be inside the data directory ({root})")

    def delete_source(self, name: str) -> None:
        found = self.find(name)
        if not found:
            raise EditError(f"No source called '{name}'")
        seq = self.sources()
        tail = _take_tail_comment(found[1])
        del seq[found[0]]
        if tail and len(seq):
            _put_tail_comment(seq[-1] if found[0] == len(seq) else seq[found[0] - 1], tail)
        elif tail:
            # ruamel would print comments of an empty list before its "[]": add them as text.
            self._after_empty_sources = tail

    def put_section(self, key: Literal["export", "rack"], value: dict[str, Any] | None) -> None:
        if not value:
            self.doc.pop(key, None)
            return
        model = ExportConfig if key == "export" else RackConfig
        try:
            model(**value)
        except ValidationError as exc:
            raise EditError(_fields(key, exc)) from None
        current = self.doc.get(key)
        if key == "export":
            # Labdex writes into this folder and runs git there. From the UI it can only be a
            # folder in the data directory; anywhere else is set in config.yaml by hand.
            old_dir = current.get("dir") if isinstance(current, dict) else None
            new_dir = str(value.get("dir") or "")
            root = self.data_dir.resolve()
            if new_dir != str(old_dir or "") and not Path(new_dir).resolve().is_relative_to(root):
                raise EditError(
                    f"export.dir: must be inside the data directory ({root}); "
                    "set other folders in config.yaml by hand"
                )
        if isinstance(current, CommentedMap):
            _replace_keys(current, _to_map(value))
        else:
            self.doc[key] = _to_map(value)

    def merged_source(self, original: str | None, data: SourceIn) -> SourceConfig:
        """The source as it would be saved, with stored secrets filled in, for a test."""
        trial = copy.deepcopy(self)
        trial.put_source(original, data)
        found = trial.find(data.name)
        assert found is not None
        return SourceConfig(**yaml.safe_load(_dump({"x": found[1]}))["x"])

    def save(self, version: str) -> str:
        # One save at a time: the version check and the write must not interleave.
        with _SAVE_LOCK:
            return self._save(version)

    def _save(self, version: str) -> str:
        current = self.path.read_text(encoding="utf-8") if self.path.exists() else ""
        if hashlib.sha256(current.encode()).hexdigest()[:16] != version:
            raise Conflict()
        text = _dump(self.doc)
        tail = getattr(self, "_after_empty_sources", None)
        if tail and "\nsources: []\n" in "\n" + text:
            text = ("\n" + text).replace("\nsources: []\n", "\nsources: []\n" + tail + "\n", 1)[1:]
        _validate(text, self.path)
        _atomic_write(self.path, text, backup=current if self.path.exists() else None)
        return hashlib.sha256(text.encode()).hexdigest()[:16]


# -- helpers ---------------------------------------------------------------------------
_SAVE_LOCK = threading.Lock()


def _is_off(value: Any) -> bool:
    """False as the scan's YAML loader reads it: ruamel keeps YAML 1.1 "no"/"off" as text."""
    if isinstance(value, str):
        return value.strip().lower() in {"false", "no", "off", "n"}
    return value is False


def _dump(doc: Any) -> str:
    buf = io.StringIO()
    _yaml().dump(doc, buf)
    return buf.getvalue()


def _last_key_holder(node: Any) -> tuple[CommentedMap, Any] | None:
    """The mapping and key whose trailing comment is the end of ``node``."""
    holder = None
    while isinstance(node, CommentedMap) and len(node):
        key = list(node)[-1]
        holder = (node, key)
        node = node[key]
    return holder


def _take_tail_comment(node: Any) -> str | None:
    """Cut the comment lines after ``node`` that are not indented inside the entry."""
    holder = _last_key_holder(node)
    if not holder:
        return None
    mapping, key = holder
    item = mapping.ca.items.get(key)
    token = item[2] if item and len(item) > 2 else None
    if token is None or "\n" not in token.value:
        return None
    lines = token.value.split("\n")
    keep = [lines[0]]  # the end-of-line comment, if any
    rest = lines[1:]
    while rest and rest[0].strip() and len(rest[0]) - len(rest[0].lstrip()) > 2:
        keep.append(rest.pop(0))
    if not "".join(rest).strip():
        return None
    token.value = "\n".join(keep) + "\n"
    return "\n".join(rest)


def _put_tail_comment(node: Any, text: str) -> None:
    holder = _last_key_holder(node)
    if holder:
        mapping, key = holder
        from ruamel.yaml.error import CommentMark
        from ruamel.yaml.tokens import CommentToken

        item = mapping.ca.items.get(key)
        kept = item[2] if item and len(item) > 2 and item[2] is not None else None
        # Keep the end-of-line comment of the last key that _take_tail_comment left in place.
        head = kept.value if kept is not None and kept.value.strip() else "\n"
        token = CommentToken(head + text, CommentMark(0), None)
        mapping.ca.items[key] = [None, None, token, None]


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value if not isinstance(value, str) else str(value)
    return str(value)


def _to_map(value: Any) -> Any:
    if isinstance(value, dict):
        m = CommentedMap()
        for k, v in value.items():
            m[k] = _to_map(v)
        return m
    return value


def _replace_keys(target: CommentedMap, new: CommentedMap | dict) -> None:
    """Update a mapping in place so comments on kept keys stay where they are."""
    for k in [k for k in target if k not in new]:
        del target[k]
    for k, v in new.items():
        if isinstance(v, dict) and isinstance(target.get(k), CommentedMap):
            _replace_keys(target[k], v)
        else:
            target[k] = v


def _mask_free(value: Any) -> Any:
    """Credentials in URLs (`http://user:pw@host`) are hidden in what the UI reads."""
    if isinstance(value, str):
        return mask_url_credentials(value)
    if isinstance(value, dict):
        return {k: _mask_free(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_free(v) for v in value]
    return value


def _keep_style(old: Any, new: Any) -> Any:
    # Keep a quoted string quoted if the value did not change.
    return old if old is not None and str(old) == str(new) and type(new) is str else new


def _clean(spec: FieldSpec | None, key: str, value: Any) -> Any:
    kind = spec.kind if spec else None
    if value is None or value == "":
        return None
    if kind == "bool":
        if not isinstance(value, bool):
            raise EditError(f"options.{key}: expected true or false")
        return None if spec and value == spec.default and key != "verify_ssl" else value
    if kind == "int":
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise EditError(f"options.{key}: expected a whole number") from None
        if not 0 < number < 65536:
            raise EditError(f"options.{key}: out of range")
        return None if spec and number == spec.default else number
    if kind == "map":
        if not isinstance(value, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in value.items()
        ):
            raise EditError(f"options.{key}: expected folder pairs")
        pairs = {k.strip(): v.strip() for k, v in value.items() if k.strip() and v.strip()}
        return _to_map(pairs) if pairs else None
    if isinstance(value, (dict, list)):
        return _to_map(value)
    if isinstance(value, str):
        return value.strip() or None
    return value


# Where the folders with Compose files are mounted into Labdex (see "Compose files" in the README).
HOSTFS = Path("/hostfs")


def _check_path_map(value: Any, old: Any) -> None:
    """A folder pair set from the UI must point under /hostfs, the read-only host mounts.

    Labdex reads the Compose files Docker names through this map, so a pair like "/: /data"
    would let it read config.yaml or the SSH key. Pairs already in config.yaml stay as they are.
    """
    kept = {str(k): str(v) for k, v in old.items()} if isinstance(old, dict) else {}
    for src, dst in value.items():
        if kept.get(str(src)) == str(dst):
            continue
        if not Path(os.path.normpath(str(dst))).is_relative_to(HOSTFS):
            raise EditError(f"options.path_map: '{dst}' must be inside {HOSTFS}")


def _fields(prefix: str, exc: ValidationError) -> str:
    return ", ".join(f"{prefix}.{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


def _validate(text: str, path: Path) -> None:
    """Check the new file with the same loaders a scan uses."""
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp) / "config.yaml"
        trial.write_text(text, encoding="utf-8")
        s = Settings(config_file=trial, demo=False)
        try:
            s.load_sources()
            s.load_export()
            s.load_rack()
        except ConfigError as exc:
            raise EditError(str(exc).replace(str(trial), path.name)) from None


def _atomic_write(path: Path, text: str, backup: str | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    if backup is not None:
        # Via a temp file (created 0600): the old backup stays whole if this write fails.
        _replace_with(path.with_name(path.name + ".bak"), backup, mode, ".config-bak-")
    _replace_with(path, text, mode, ".config-")


def _replace_with(path: Path, text: str, mode: int, prefix: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=prefix, suffix=".yaml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def ssh_key(data_dir: Path, create: bool) -> dict[str, Any]:
    """The SSH key Linux sources use: data/ssh/id_ed25519. Only the public half leaves here."""
    private = data_dir / "ssh" / "id_ed25519"
    public = private.with_name("id_ed25519.pub")
    if not private.exists() and create:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        key = Ed25519PrivateKey.generate()
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        pub = key.public_key().public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
        )
        private.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(private.parent, 0o700)
        fd = os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(pem)
            public.write_text(pub.decode() + " labdex\n", encoding="utf-8")
        except BaseException:
            # A half-written pair would block the next try: start over then.
            private.unlink(missing_ok=True)
            public.unlink(missing_ok=True)
            raise
    if not private.exists():
        return {"exists": False, "path": str(private), "public_key": None}
    if not public.exists() and create:
        _write_public_half(private, public)
    pub_text = public.read_text(encoding="utf-8").strip() if public.exists() else None
    return {"exists": True, "path": str(private), "public_key": pub_text}


def _write_public_half(private: Path, public: Path) -> None:
    """Recreate id_ed25519.pub from the private key, for a pair that lost its public half."""
    from cryptography.hazmat.primitives import serialization

    try:
        key = serialization.load_ssh_private_key(private.read_bytes(), password=None)
    except (ValueError, TypeError, OSError):
        return  # not a key Labdex can read; the UI then shows no public key
    pub = key.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )
    # Atomic, so a failed write leaves no empty .pub that a retry would hand out.
    _replace_with(public, pub.decode() + " labdex\n", 0o644, ".pub-")
