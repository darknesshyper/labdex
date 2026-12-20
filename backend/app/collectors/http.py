"""HTTP helpers shared by the collectors that read a web API (proxies, DNS servers).

Collectors only ever read: these helpers offer GET and nothing else. Logins that need a POST
(NPM, Pi-hole) do it themselves on the session returned here.
"""

from __future__ import annotations

from typing import Any

import requests

from app.config import SourceConfig

TIMEOUT = 10


def session(source: SourceConfig, *, basic_auth: bool = False) -> requests.Session:
    """A session that honours `verify_ssl`, and with `basic_auth` the `username`/`password`."""
    s = requests.Session()
    s.verify = source.options.get("verify_ssl", True)
    if basic_auth and source.options.get("username"):
        s.auth = (source.options["username"], source.options.get("password", ""))
    return s


def base_url(source: SourceConfig) -> str:
    return source.options["url"].rstrip("/")


def get_json(s: requests.Session, url: str, **kwargs: Any) -> Any:
    r = s.get(url, timeout=TIMEOUT, **kwargs)
    r.raise_for_status()
    return r.json()
