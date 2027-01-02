"""Secrets never leave the host: values of secret-looking variables are masked before storage."""

from __future__ import annotations

import re
from typing import Any

# The short ones only count at the end of a word: DB_PW and SMTP_CREDS, but not UPWARD.
_SHORT_WORDS = r"(?:PW|CREDS?|PSK|PRESHARED|(?<![A-Za-z])PIN)(?![A-Za-z])"
_SECRET_WORDS = rf"PASS|PWD|SECRET|TOKEN|KEY|CREDENTIAL|PRIVATE|AUTH|SALT|DSN|{_SHORT_WORDS}"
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


# Addresses that are a secret themselves: whoever has one can post to the channel or use the bot.
_SECRET_URL = re.compile(
    r"(https?://(?:(?:[a-z]+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/"
    r"|hooks\.slack(?:-gov)?\.com/(?:services|workflows|triggers)/"
    r"|api\.telegram\.org/(?:file/)?bot"
    r"|[a-z0-9-]+\.webhook\.office\.com/"
    r"|hc-ping\.com/)"
    # The same in the notation of Apprise and shoutrrr.
    r"|\b(?:tgram|telegram|discord|slack|pover|pushover|pbul|pushbullet|gotifys?|msteams|teams)://)"
    r"[^\s\"'`,;<>]+",
    re.IGNORECASE,
)
# Tokens that can be told by their form, whatever the variable is called.
_TOKEN_FORM = re.compile(
    r"(?<![\w-])eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]*"  # a JSON Web Token
    r"|(?<![\w-])(?:gh[pousr]_|github_pat_|glpat-|xox[abeprs]-|xapp-|tskey-|dop_v1_)[\w-]{16,}"
    r"|(?<![\w-])(?:sk-|hf_)(?=[\w-]*\d)[\w-]{16,}"  # also starts ordinary names: needs a digit
)

# Quoted text, also with escaped quotes as in JSON inside a shell string, or a single word.
_VALUE = r"""\\"[^"\\]*\\"|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s"']+"""
# A whole word that contains a secret word. It is matched once from its start and never
# shortened: trying every part of a long one takes quadratic time.
_NAME = rf"(?<![A-Za-z0-9_.-])(?=[A-Za-z0-9_.-]*(?:{_SECRET_WORDS}))(?P<name>[A-Za-z0-9_.-]++)"

# `--password=x`, `--api-token x`, `DB_PASS: x`, `secret = x`, `"token": "x"` in command lines
# and config text. The value of an HTTP header may start with its scheme: `Bearer x`.
_SECRET_ARG = re.compile(
    rf"{_NAME}(?P<sep>[ \t]*=[ \t]*|(?:\\?[\"'])?[ \t]*:[ \t]*|"
    r"(?<=[A-Za-z0-9_.-])[ \t]+(?=[^-\s=:]))"
    rf"(?P<value>(?:Bearer|Basic|Digest|Token|ApiKey)[ \t]+[^\s\"']+|{_VALUE})",
    re.IGNORECASE,
)
# `"DB_PASS=two words"`: the quotes stand around the whole assignment. A shell script
# (`sh -c "TOKEN=x app"`) goes on after the value, so it is left to the pattern above.
_QUOTED_ASSIGNMENT = re.compile(
    rf"(?<!-c )(?P<quote>[\"']){_NAME}(?P<sep>=|:[ \t]+)"
    r"(?P<value>(?:(?!(?P=quote))[^\\\n]|\\.){1,1000})(?=(?P=quote))",
    re.IGNORECASE,
)
# `password: two words` on a line of its own, as in a config file or a note.
_PASSWORD_LINE = re.compile(
    r"^[ \t]*(?:-[ \t]+)?(?=[A-Za-z0-9_.-]*(?:PASS|PWD|SECRET|TOKEN|CREDENTIAL|API_?KEY|[_.-]KEY"
    rf"|{_SHORT_WORDS}))"
    r"(?P<name>[A-Za-z0-9_.-]++)"
    r"(?P<sep>[ \t]*:[ \t]+|[ \t]+=[ \t]+)(?P<value>[^\s\"'].*)$",
    re.IGNORECASE | re.MULTILINE,
)
# A bearer token under a name that does not look secret. Tokens have digits, prose does not.
_BEARER = re.compile(r"\b(Bearer[ \t]+)(?=[^\s\"']*\d)[^\s\"']{8,}", re.IGNORECASE)
_PASSWORD_NAME = re.compile(rf"PASS|SECRET|TOKEN|CREDENTIAL|{_SHORT_WORDS}", re.IGNORECASE)
_SWITCH = re.compile(r"true|false|yes|no|on|off", re.IGNORECASE)

# Tools whose option for a password has no telling name: (tool, option, value in the same word).
_TOOL_OPTIONS = (
    (r"(?:redis|valkey)-cli", r"-a", False),
    (r"(?:mysql|mariadb)[a-z_-]*", r"-p", True),  # `-p x` asks for the password, x is a database
    (r"curl", r"-[A-Za-z]*u|--user|--proxy-user", False),
    (r"sshpass", r"-p", False),
    (r"mosquitto_(?:pub|sub|rr)", r"-P", False),
    (r"ldap[a-z]+", r"-w", False),
    (r"mongo[a-z]*", r"-p", False),
)
# The option belongs to the tool up to the next command; the limit keeps long lines cheap.
_TOOL_TEXT = [
    re.compile(
        rf"(?P<head>(?<![\w.-]){tool}(?![\w.-])(?:[^\n|;&]{{0,500}}?[ \t])?(?:{option})"
        rf"{'' if attached else '(?:=|[ \t]*)'})(?P<value>{_VALUE})"
    )
    for tool, option, attached in _TOOL_OPTIONS
]
_TOOL_ARGV = [
    (
        re.compile(rf"(?:.*/)?{tool}"),
        re.compile(rf"(?P<head>(?:{option})=?)(?P<value>.*)"),
        attached,
    )
    for tool, option, attached in _TOOL_OPTIONS
]


def _keeps_value(name: str, value: str) -> bool:
    """File names are not secrets: KeyFile=/etc/x.pem, --tls-key ./key.pem, PASSWORD_FILE=...
    A password itself may start with "/", so only key-like names keep path values. Neither are
    switches such as PrivateTmp=yes in a unit file."""
    is_password = _PASSWORD_NAME.search(name) is not None
    return (
        value == MASK
        or (not is_password and _SWITCH.fullmatch(value) is not None)
        or (not is_password and value.startswith(("/", "./")))
        or name.upper().endswith(("FILE", "PATH", "DIR"))
    )


def _hide(value: str) -> str:
    """The mask in place of a value, inside the quotes the value had."""
    quote = re.match(r"\\?[\"']|", value).group(0)
    return f"{quote}{MASK}{quote}"


def mask_text(text: str) -> str:
    """Mask secret-looking assignments and options plus URL credentials in free text.

    A space only separates a name from its value for options (``--password x``), so plain prose
    like "Description=Auth service" keeps its words.
    """

    def argument(m: re.Match[str]) -> str:
        name, sep, value = m.group("name"), m.group("sep"), m.group("value")
        if sep.strip() == "" and not name.startswith("-"):
            return m.group(0)
        if _keeps_value(name, value.strip("\\\"'")):
            return m.group(0)
        return f"{name}{sep}{_hide(value)}"

    def whole(m: re.Match[str]) -> str:
        if _keeps_value(m.group("name"), m.group("value")):
            return m.group(0)
        return m.group(0)[: m.start("value") - m.start()] + MASK

    text = _PASSWORD_LINE.sub(whole, text)
    text = _QUOTED_ASSIGNMENT.sub(whole, text)
    text = _SECRET_ARG.sub(argument, text)
    for pattern in _TOOL_TEXT:
        text = pattern.sub(lambda m: m.group("head") + _hide(m.group("value")), text)
    text = _BEARER.sub(rf"\1{MASK}", text)
    text = _SECRET_URL.sub(rf"\1{MASK}", text)
    text = _TOKEN_FORM.sub(MASK, text)
    return mask_url_credentials(text)


_URL_HOST = re.compile(r"[a-z][a-z0-9+.-]*://[^/?#]*", re.IGNORECASE)


def mask_url(url: str) -> str:
    """For a value that is one URL: the port in `https://auth.example:8443/` is not the value of
    a secret called `auth.example`."""
    url = _SECRET_URL.sub(rf"\1{MASK}", url)  # needs the host and the path together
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
    out: list[Any] = []
    hide_next = False
    tool: tuple[re.Pattern[str], bool] | None = None
    previous = ""
    for arg in args:
        text = str(arg)
        if hide_next:  # the value of a secret option, even if it starts with "-"
            out.append(MASK)
            hide_next, tool = False, None  # `sshpass -p x ssh -p 22`: only the first -p
            previous = text
            continue
        hide_next = text.startswith("-") and "=" not in text and is_secret_name(text)
        # Numbers and booleans keep their type; only text can carry a credential.
        masked = mask_text(arg) if isinstance(arg, str) else arg
        name, _, value = text.partition("=")
        # One argument is one value, spaces included: `--password=two words`.
        if (
            " " in value
            and previous != "-c"
            and re.fullmatch(r"[\w.-]+", name)
            and is_secret_name(name)
            and not _keeps_value(name, value)
        ):
            masked = f"{name}={MASK}"
        tool = next(((o, a) for t, o, a in _TOOL_ARGV if t.fullmatch(text)), tool)
        if tool and (option := tool[0].fullmatch(text)):
            if option.group("value"):
                masked = option.group("head") + MASK
            elif not tool[1]:
                hide_next = True
        out.append(masked)
        previous = text
    return out
