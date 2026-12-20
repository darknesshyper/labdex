"""HTTP helpers shared by the collectors that read a web API (proxies, DNS servers).

Collectors only ever read: these helpers offer GET and nothing else. Logins that need a POST
(NPM, Pi-hole) do it themselves on the session returned here.
"""

from __future__ import annotations

from typing import Any

import requests

TIMEOUT = 10


def session(o: Any, *, basic_auth: bool = False) -> requests.Session:
    """A session that honours `verify_ssl`, and with `basic_auth` the `username`/`password`
    of the parsed options `o`."""
    s = requests.Session()
    s.verify = o.verify_ssl
    if basic_auth and getattr(o, "username", None):
        s.auth = (o.username, o.password or "")
    return s


def base_url(o: Any) -> str:
    return o.url.rstrip("/")


def get_json(s: requests.Session, url: str, **kwargs: Any) -> Any:
    r = s.get(url, timeout=TIMEOUT, **kwargs)
    r.raise_for_status()
    return r.json()
