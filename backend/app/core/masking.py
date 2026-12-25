"""Secrets never leave the host: values of secret-looking variables are masked before storage."""

from __future__ import annotations

import re
from typing import Any

_SECRET_WORDS = "PASS|PWD|SECRET|TOKEN|KEY|CREDENTIAL|PRIVATE|AUTH|SALT|DSN"
SECRET_PATTERN = re.compile(rf"({_SECRET_WORDS})", re.IGNORECASE)
MASK = "********"
# Shell variables that match the pattern but only hold a folder.
_NOT_SECRET = {"PWD", "OLDPWD"}


def is_secret_name(name: str) -> bool:
    """Whether a variable, option or key name suggests that its value is a secret."""
    # Only the exact shell variables are exempt: a lowercase `pwd` is usually a password.
    return name not in _NOT_SECRET and SECRET_PATTERN.search(name) is not None


def mask_env(env: dict[str, str]) -> dict[str, str]:
    """Values of secret-looking names are masked; other values still lose credentials in URLs
    and secret options inside them (`DATABASE_URL=postgres://app:pw@db/app`)."""
    return {
        k: (MASK if is_secret_name(k) else mask_text(v)) if v else v for k, v in sorted(env.items())
    }


def mask_assignment(item: str) -> str:
    """`NAME=value` as in an env list or a label list."""
    name, sep, value = item.partition("=")
    if not (sep and value):
        return item
    return f"{name}={MASK}" if is_secret_name(name) else f"{name}={mask_text(value)}"


# Userinfo ends at the last "@" before the host: a password may itself contain "@".
_URL_USERINFO = re.compile(r"([a-z][a-z0-9+.-]{0,30}://)[^/?#\s]+@", re.IGNORECASE)


def mask_url_credentials(text: str) -> str:
    """Hide user:password in every URL inside free text, such as an exception message."""
    return _URL_USERINFO.sub(rf"\1{MASK}@", text)


# `--password=x`, `--api-token x`, `DB_PASS: x`, `secret=x` in command lines and config text.
_SECRET_ARG = re.compile(
    # Only from the start of a word: trying every letter of a long one takes quadratic time.
    rf"(?<![A-Za-z0-9_.-])(?P<name>(?:--?)?[A-Za-z0-9_.-]*(?:{_SECRET_WORDS})"
    r"[A-Za-z0-9_.-]*)(?P<sep>=|:[ \t]*|(?<=[A-Za-z0-9_.-])[ \t]+(?=[^-\s]))"
    r"""(?P<value>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s"']+)""",
    re.IGNORECASE,
)
_PASSWORD_NAME = re.compile(r"PASS|SECRET|TOKEN|CREDENTIAL", re.IGNORECASE)


def mask_text(text: str) -> str:
    """Mask secret-looking assignments and options plus URL credentials in free text.

    A space only separates a name from its value for options (``--password x``), so plain prose
    like "Description=Auth service" keeps its words.
    """

    def repl(m: re.Match[str]) -> str:
        name, sep, value = m.group("name"), m.group("sep"), m.group("value")
        if sep.strip() == "" and not name.startswith("-"):
            return m.group(0)
        # File names are not secrets: KeyFile=/etc/x.pem, --tls-key ./key.pem, PASSWORD_FILE=...
        # A password itself may start with "/", so only key-like names keep path values.
        bare = value.strip("\"'")
        is_password = _PASSWORD_NAME.search(name) is not None
        if (
            bare == MASK
            or (not is_password and bare.startswith(("/", "./")))
            or name.upper().endswith(("FILE", "PATH", "DIR"))
        ):
            return m.group(0)
        quote = value[0] if value[0] in "\"'" else ""
        return f"{name}{sep}{quote}{MASK}{quote}"

    return mask_url_credentials(_SECRET_ARG.sub(repl, text))


_URL_HOST = re.compile(r"[a-z][a-z0-9+.-]*://[^/?#]*", re.IGNORECASE)


def mask_url(url: str) -> str:
    """For a value that is one URL: the port in `https://auth.example:8443/` is not the value of
    a secret called `auth.example`."""
    host = _URL_HOST.match(url)
    end = host.end() if host else 0
    return mask_url_credentials(url[:end]) + mask_text(url[end:])


def mask_argv(args: list[Any] | str | None) -> list[Any] | str | None:
    """A command as a list of arguments (`["redis-server", "--requirepass", "pw"]`): each
    argument is masked as text, and the argument after a secret-looking option is masked too."""
    if args is None:
        return None
    if isinstance(args, str):
        return mask_text(args)
    out: list[str] = []
    hide_next = False
    for arg in args:
        text = str(arg)
        if hide_next:  # the value of a secret option, even if it starts with "-"
            out.append(MASK)
            hide_next = False
            continue
        hide_next = text.startswith("-") and "=" not in text and is_secret_name(text)
        # Numbers and booleans keep their type; only text can carry a credential.
        out.append(mask_text(arg) if isinstance(arg, str) else arg)
    return out
