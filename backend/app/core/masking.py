"""Secrets never leave the host: values of secret-looking variables are masked before storage."""

from __future__ import annotations

import re

SECRET_PATTERN = re.compile(r"(PASS|SECRET|TOKEN|KEY|CREDENTIAL|PRIVATE|AUTH|SALT)", re.IGNORECASE)
MASK = "********"


def mask_env(env: dict[str, str]) -> dict[str, str]:
    return {k: (MASK if SECRET_PATTERN.search(k) and v else v) for k, v in sorted(env.items())}


# Userinfo ends at the last "@" before the host: a password may itself contain "@".
_URL_USERINFO = re.compile(r"([a-z][a-z0-9+.-]*://)[^/?#\s]+@", re.IGNORECASE)


def mask_url_credentials(text: str) -> str:
    """Hide user:password in every URL inside free text, such as an exception message."""
    return _URL_USERINFO.sub(rf"\1{MASK}@", text)


# `--password=x`, `--api-token x`, `DB_PASS: x`, `secret=x` in command lines and config text.
_SECRET_ARG = re.compile(
    r"(?P<name>(?:--?)?[A-Za-z0-9_.-]*(?:PASS|SECRET|TOKEN|KEY|CREDENTIAL|PRIVATE|AUTH|SALT)"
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
