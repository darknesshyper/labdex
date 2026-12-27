"""Reads tags and digests from image registries (issue #75).

GET for the list of tags, HEAD for the digest of a tag, nothing else: no image is pulled, and
Docker Hub does not count these requests as pulls. No login is sent, so private images stay
unknown. The API: https://github.com/opencontainers/distribution-spec/blob/main/spec.md
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

log = logging.getLogger("labdex.registry")

API_HOSTS = {"docker.io": "registry-1.docker.io"}
TIMEOUT = 10
MAX_PAGES = 200  # of 1000 tags; some registries send fewer per page
RETRY_WAITS = (1, 2, 5)  # seconds, after "too many requests"
# What a tag can point to. Without this list a registry may answer with another digest than
# the one Docker stores.
MANIFESTS = ", ".join(
    f"application/vnd.{kind}+json"
    for kind in (
        "oci.image.index.v1",
        "docker.distribution.manifest.list.v2",
        "oci.image.manifest.v1",
        "docker.distribution.manifest.v2",
    )
)


class RegistryError(Exception):
    """`code` says why; the UI translates it (updates.reason.*)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Registry:
    """One registry. After it stopped answering, it is not asked again: every later call
    fails with the same error."""

    def __init__(self, host: str):
        self.host = host
        self._api = f"https://{API_HOSTS.get(host, host)}/v2"
        self._http = requests.Session()
        self._tokens: dict[str, str] = {}
        self._gave_up: str | None = None

    def tags(self, repository: str) -> list[str]:
        url = f"{self._api}/{repository}/tags/list?n=1000"
        tags: list[str] = []
        for _ in range(MAX_PAGES):
            response = self._ask("GET", url, repository)
            if response.status_code != 200:
                raise RegistryError("no_access" if response.status_code == 404 else "failed")
            tags += _json(response).get("tags") or []
            following = response.links.get("next", {}).get("url")
            if not following:
                return tags
            url = urljoin(response.url, following)
            if urlsplit(url)[:2] != urlsplit(response.url)[:2]:
                break  # the token is only meant for this host
        raise RegistryError("failed")

    def digest(self, repository: str, tag: str) -> str | None:
        """What the tag points to; None if the registry has no such tag."""
        response = self._ask("HEAD", f"{self._api}/{repository}/manifests/{tag}", repository)
        if response.status_code == 404:
            return None
        digest = response.headers.get("Docker-Content-Digest")
        if response.status_code != 200 or not digest:
            raise RegistryError("failed")
        return digest

    def _ask(self, method: str, url: str, repository: str) -> requests.Response:
        """Public images need a token as well, which the registry hands out to anyone."""
        response = self._send(method, url, repository)
        if response.status_code == 401:
            self._tokens[repository] = self._token(response, repository)
            # Some hosts only forward to another registry, which is the one that wants it.
            response = self._send(method, response.url, repository)
        if response.status_code in (401, 403):
            raise RegistryError("no_access")
        return response

    def _token(self, refused: requests.Response, repository: str) -> str:
        challenge = refused.headers.get("WWW-Authenticate", "")
        values = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = values.get("realm", "")
        if not challenge.lower().startswith("bearer ") or not realm.startswith("https://"):
            raise RegistryError("no_access")
        query = {"scope": values.get("scope") or f"repository:{repository}:pull"}
        if service := values.get("service"):
            query["service"] = service
        response = self._send("GET", realm, params=query)
        if response.status_code != 200:
            raise RegistryError("no_access" if 400 <= response.status_code < 500 else "failed")
        answer = _json(response)
        token = answer.get("token") or answer.get("access_token")
        if not isinstance(token, str):
            raise RegistryError("failed")
        return token

    def _send(
        self, method: str, url: str, repository: str | None = None, **kwargs: Any
    ) -> requests.Response:
        if self._gave_up:
            raise RegistryError(self._gave_up)
        headers = {"Accept": MANIFESTS if method == "HEAD" else "application/json"}
        if token := self._tokens.get(repository or ""):
            headers["Authorization"] = f"Bearer {token}"
        for wait in (*RETRY_WAITS, None):
            try:
                response = self._http.request(
                    method, url, headers=headers, timeout=TIMEOUT, allow_redirects=True, **kwargs
                )
            except requests.RequestException as exc:
                log.warning("Registry %s does not answer: %s", self.host, exc.__class__.__name__)
                self._gave_up = "unreachable"
                break
            if response.status_code != 429:
                return response
            pause = response.headers.get("Retry-After", "")
            if wait is None or (pause.isdigit() and int(pause) > max(RETRY_WAITS)):
                log.warning("Registry %s: too many requests, trying again later", self.host)
                self._gave_up = "rate_limited"
                break
            time.sleep(wait)
        raise RegistryError(self._gave_up)


def _json(response: requests.Response) -> dict[str, Any]:
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise RegistryError("failed")
    return answer
