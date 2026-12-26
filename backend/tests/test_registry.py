"""Asking image registries (issue #75). Nothing here reaches a network."""

import json
from types import SimpleNamespace

import pytest
import requests

from app.collectors import image_registry as registry
from app.collectors.image_registry import Registry, RegistryError

HUB = "https://registry-1.docker.io/v2/library/traefik"
GHCR = "https://ghcr.io/v2/org/app"
TOKEN = "https://auth.example/token?scope=repository%3Alibrary%2Ftraefik%3Apull&service=hub.example"
CHALLENGE = 'Bearer realm="https://auth.example/token",service="hub.example"'


def reply(status=200, body=None, **headers):
    return status, body, {name.replace("_", "-"): value for name, value in headers.items()}


def with_token(answer, token="t0ken"):
    """An answer that only comes with the right token."""
    refused = reply(401, WWW_Authenticate=CHALLENGE)
    return lambda authorization: answer if authorization == f"Bearer {token}" else refused


@pytest.fixture
def web(monkeypatch):
    """Registries as far as a test needs them: what a URL answers, one after the other; the
    last answer stays."""
    web = SimpleNamespace(answers={}, calls=[], waits=[])

    def request(self, method, url, params=None, headers=None, **_kwargs):
        url = requests.Request(method, url, params=params).prepare().url
        web.calls.append((method, url, headers.get("Authorization")))
        left = web.answers[url]
        answer = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(answer, Exception):
            raise answer
        status, body, extra = answer(headers.get("Authorization")) if callable(answer) else answer
        response = requests.Response()
        response.status_code = status
        response.headers.update(extra)
        response.url = extra.get("final-url", url)
        response._content = json.dumps(body).encode()
        return response

    monkeypatch.setattr(requests.Session, "request", request)
    monkeypatch.setattr(registry.time, "sleep", web.waits.append)
    return web


def error(call, *args):
    with pytest.raises(RegistryError) as err:
        call(*args)
    return err.value.code


def test_docker_hub_with_an_anonymous_token(web):
    web.answers = {
        f"{HUB}/manifests/v3.2": [with_token(reply(Docker_Content_Digest="sha256:abc"))],
        f"{HUB}/tags/list?n=1000": [with_token(reply(body={"tags": ["v3.2", "v3.6"]}))],
        TOKEN: [reply(body={"token": "t0ken"})],
    }
    hub = Registry("docker.io")
    assert hub.digest("library/traefik", "v3.2") == "sha256:abc"
    assert hub.tags("library/traefik") == ["v3.2", "v3.6"]
    # HEAD and GET only: no image is pulled. The token is asked for once, without a login.
    assert web.calls == [
        ("HEAD", f"{HUB}/manifests/v3.2", None),
        ("GET", TOKEN, None),
        ("HEAD", f"{HUB}/manifests/v3.2", "Bearer t0ken"),
        ("GET", f"{HUB}/tags/list?n=1000", "Bearer t0ken"),
    ]


def test_tags_come_in_pages(web):
    web.answers = {
        f"{GHCR}/tags/list?n=1000": [
            reply(body={"tags": ["1", "2"]}, Link='</v2/org/app/tags/list?last=2>; rel="next"')
        ],
        f"{GHCR}/tags/list?last=2": [reply(body={"tags": ["3"]})],
    }
    assert Registry("ghcr.io").tags("org/app") == ["1", "2", "3"]


def test_a_registry_that_forwards_to_another_one(web):
    """The other one wants the token, so the request with the token goes there."""
    web.answers = {
        "https://short.example/v2/org/app/manifests/1.0": [
            reply(401, WWW_Authenticate=CHALLENGE, final_url=f"{GHCR}/manifests/1.0")
        ],
        "https://auth.example/token?scope=repository%3Aorg%2Fapp%3Apull&service=hub.example": [
            reply(body={"access_token": "t0ken"})
        ],
        f"{GHCR}/manifests/1.0": [with_token(reply(Docker_Content_Digest="sha256:abc"))],
    }
    assert Registry("short.example").digest("org/app", "1.0") == "sha256:abc"


@pytest.mark.parametrize("link", ["https://elsewhere.example/v2/x", "http://ghcr.io/v2/x"])
def test_a_token_does_not_follow_a_page_to_another_host(web, link):
    web.answers = {f"{GHCR}/tags/list?n=1000": [reply(body={}, Link=f'<{link}>; rel="next"')]}
    assert error(Registry("ghcr.io").tags, "org/app") == "failed"
    assert len(web.calls) == 1


def test_endless_pages_end(web, monkeypatch):
    monkeypatch.setattr(registry, "MAX_PAGES", 3)
    url = f"{GHCR}/tags/list?n=1000"
    web.answers = {url: [reply(body={"tags": ["1"]}, Link=f'<{url}>; rel="next"')]}
    assert error(Registry("ghcr.io").tags, "org/app") == "failed"
    assert len(web.calls) == 3


def test_tag_that_is_gone(web):
    web.answers = {f"{GHCR}/manifests/1.0": [reply(404)]}
    assert Registry("ghcr.io").digest("org/app", "1.0") is None


@pytest.mark.parametrize(
    ("answer", "token", "code"),
    [
        (reply(404), None, "no_access"),
        (reply(403), None, "no_access"),
        (reply(401, WWW_Authenticate='Basic realm="x"'), None, "no_access"),
        (
            reply(401, WWW_Authenticate='Bearer realm="http://auth.example/token"'),
            None,
            "no_access",
        ),
        (reply(401, WWW_Authenticate=CHALLENGE), reply(403), "no_access"),
        (reply(401, WWW_Authenticate=CHALLENGE), reply(body={"token": "wrong"}), "no_access"),
        (reply(401, WWW_Authenticate=CHALLENGE), reply(500), "failed"),
        (reply(401, WWW_Authenticate=CHALLENGE), reply(body={}), "failed"),
        (reply(500), None, "failed"),
        (reply(body=["not", "an", "object"]), None, "failed"),
    ],
)
def test_no_answer_has_a_reason(web, answer, token, code):
    web.answers = {f"{HUB}/tags/list?n=1000": [answer], TOKEN: [token]}
    assert error(Registry("docker.io").tags, "library/traefik") == code


def test_too_many_requests_once(web):
    web.answers = {f"{GHCR}/manifests/1.0": [reply(429), reply(Docker_Content_Digest="sha256:a")]}
    assert Registry("ghcr.io").digest("org/app", "1.0") == "sha256:a"
    assert web.waits == [1]


@pytest.mark.parametrize(
    ("answer", "code", "calls"),
    [
        (reply(429), "rate_limited", 4),
        (reply(429, Retry_After="3600"), "rate_limited", 1),  # no use waiting for that
        (requests.ConnectionError("refused"), "unreachable", 1),
        (requests.Timeout("slow"), "unreachable", 1),
    ],
)
def test_a_registry_that_gave_up_is_left_alone(web, answer, code, calls):
    web.answers = {f"{GHCR}/manifests/1.0": [answer]}
    ghcr = Registry("ghcr.io")
    assert error(ghcr.digest, "org/app", "1.0") == code
    assert error(ghcr.tags, "org/other") == code
    assert len(web.calls) == calls
