"""Image references, and which tag of an image is newer than another (issue #75).

Tags follow no standard. Two of them are only compared when they look the same apart from
their numbers: `16.4-alpine` with `17.2-alpine`, but not with `17.2` or `17.2-rc1-alpine`.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from typing import NamedTuple

# Other names of a registry. lscr.io only forwards to the same images on ghcr.io.
_ALIASES = {
    "index.docker.io": "docker.io",
    "registry-1.docker.io": "docker.io",
    "registry.hub.docker.com": "docker.io",
    "lscr.io": "ghcr.io",
}
_HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*(:\d+)?")
_REPOSITORY = re.compile(r"[a-z0-9]+([._-]+[a-z0-9]+)*(/[a-z0-9]+([._-]+[a-z0-9]+)*)*")
_TAG = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}")
_IMAGE_ID = re.compile(r"sha256:.*|[0-9a-f]{12}|[0-9a-f]{64}")


class ImageRef(NamedTuple):
    registry: str  # docker.io, ghcr.io, registry.example.com:5000
    repository: str  # library/traefik
    tag: str  # empty: pinned to a digest only
    digest: str = ""  # sha256:...

    def __str__(self) -> str:
        name = f"{self.registry}/{self.repository}"
        return name + (self.tag and f":{self.tag}") + (self.digest and f"@{self.digest}")


def parse_reference(text: str) -> ImageRef | None:
    """As Docker reads it: `traefik` is docker.io/library/traefik:latest. None for an image ID
    and for anything that is not a reference."""
    name, _, digest = text.partition("@")
    if _IMAGE_ID.fullmatch(name):
        return None
    host, slash, rest = name.partition("/")
    if not slash or not (re.search(r"[.:]", host) or host == "localhost"):
        host, rest = "docker.io", name
    repository, _, tag = rest.partition(":")
    host = _ALIASES.get(host.lower(), host.lower())
    if host == "docker.io" and "/" not in repository:
        repository = f"library/{repository}"
    if not tag and not digest:
        tag = "latest"
    if not (_HOST.fullmatch(host) and _REPOSITORY.fullmatch(repository)):
        return None
    if tag and not _TAG.fullmatch(tag):
        return None
    return ImageRef(host, repository, tag, digest)


# A version, or a date such as 2024-12-19 (MinIO adds the time: 2024-12-18T13-15-44Z). A single
# number only counts if it stands alone or behind a v: `amd64` and `pg16` name something else.
_DATE = r"\d{4}-\d\d-\d\d(?:T\d\d-\d\d-\d\dZ)?"
_ALONE = r"(?:(?<![a-zA-Z0-9])|(?<=(?<![a-zA-Z0-9])v))"
_VERSION = re.compile(rf"{_DATE}|\d+(?:\.\d+)+|{_ALONE}\d+")
# Numbers of a build, a pre-release or the Alpine release below, and days such as 20241219:
# next to a version they only break a tie.
_DAY = r"20\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?:\d{4}|\d{6})?"
_COUNTER = re.compile(
    rf"(?<![a-zA-Z0-9.]){_DAY}(?![a-zA-Z0-9.])"
    rf"|(?<![a-zA-Z])(?:alpine|(?:alpha|beta|rc|ls|b|r)[.-]?(?!{_DATE}))\d+(?:\.\d+)*"
)
# Any other number of this length is a commit, or the serial number of a build.
_COMMIT = re.compile(
    rf"(?<![a-zA-Z0-9.])(?!{_DAY}(?![a-zA-Z0-9.]))[0-9a-f]{{7,64}}(?![a-zA-Z0-9.])"
)
_PULL_REQUEST = re.compile(r"(?<![a-z])pr-?\d+", re.IGNORECASE)
_NUMBER = re.compile(r"\d+")
BY_DATE = 1000  # the "major version" of tags that start with a year or a date
MAX_MAJOR_STEP = 2
ENOUGH_RELEASES = 3


class TagVersion(NamedTuple):
    shape: str  # the tag with * for its version: `*-alpine#.#`
    numbers: tuple[int, ...]
    counters: tuple[int, ...]
    dotted: bool  # 3.6 or 3.6.1, not 3
    v: bool  # written as v3.6

    @property
    def major(self) -> int:
        return min(self.numbers[0], BY_DATE)


def _numbers(text: str) -> tuple[int, ...]:
    return tuple(map(int, _NUMBER.findall(text)))


def read_version(tag: str) -> TagVersion | None:
    """None for tags without a version, such as `latest`, `main`, `pr-12` or a commit."""
    if _PULL_REQUEST.search(tag):
        return None
    # Builds of any commit are compared by the version next to it.
    text = _COMMIT.sub("@", tag)
    counters = list(_COUNTER.finditer(text))
    versions = [
        m
        for m in _VERSION.finditer(text)
        if not any(c.start() <= m.start() < c.end() for c in counters)
    ]
    if not versions:
        if not counters:
            return None
        # As in `server-b4567` or `bookworm-20241219`: no major version, so all have 0.
        shape = _COUNTER.sub(lambda m: _NUMBER.sub("#", m[0]), text)
        counted = tuple(n for c in counters for n in _numbers(c[0]))
        return TagVersion(shape, (0,), counted, False, False)
    # The most detailed number: 0.2.0 in `pg16-v0.2.0`. The first one if several are.
    version = max(versions, key=lambda m: len(_NUMBER.findall(m[0])))
    numbers = _numbers(version[0])
    before, after = text[: version.start()], text[version.end() :]
    v = bool(re.search(r"(?<![a-zA-Z0-9])v$", before))
    mark = "*"
    if numbers[0] >= BY_DATE and not ("." in version[0] and 2000 <= numbers[0] < 2100):
        # Not comparable with a version: 2024-12-19, 240915 or 20240303.2.
        mark = _NUMBER.sub("#", version[0]).replace("#", "*" * len(str(numbers[0])), 1)
    return TagVersion(
        shape=(before.removesuffix("v") if v else before)
        + mark
        + _COUNTER.sub(lambda m: _NUMBER.sub("#", m[0]), after),
        numbers=numbers,
        counters=tuple(n for c in _COUNTER.finditer(after) for n in _numbers(c[0])),
        dotted="." in version[0],
        v=v,
    )


def newer_tags(current: str, tags: Iterable[str]) -> tuple[str | None, str | None]:
    """The newest tag of the same major version, and the newest one of a later major version."""
    mine = read_version(current)
    if mine is None:
        return None, None
    parts = len(mine.numbers)

    def is_newer(other: TagVersion) -> bool:
        both = min(parts, len(other.numbers))
        if other.numbers[:both] != mine.numbers[:both]:
            return other.numbers[:both] > mine.numbers[:both]
        return len(other.numbers) == parts and other.counters > mine.counters

    def rank(item: tuple[TagVersion, str]) -> tuple:
        # Of `3.6`, `3.6.1` and `v3.6`, prefer the one written like the current tag.
        version, tag = item
        numbers, alike = version.numbers, len(version.numbers) == parts
        return numbers[:parts], alike, numbers, version.counters, version.v == mine.v, tag

    newer: dict[int, list[tuple[TagVersion, str]]] = defaultdict(list)
    releases: dict[int, set[tuple[int, ...]]] = defaultdict(set)
    for tag in tags:
        version = read_version(tag)
        if version is None or version.shape != mine.shape:
            continue
        if version.dotted:
            releases[version.major].add(version.numbers)
        if version.dotted == mine.dotted and is_newer(version):
            newer[version.major].append((version, tag))

    same_major = newer.pop(mine.major, [])
    latest = mine.major
    for major in sorted(newer):
        # Some images carry stray tags, such as 20.04.1 (of the Ubuntu below) next to 5.0.3. A
        # number out of line counts once it has a few releases: Gitea went from 1.27 to 28.0.
        in_line = major - latest <= MAX_MAJOR_STEP and any(
            len(version.numbers) == parts for version, _ in newer[major]
        )
        if not in_line and len(releases[major]) < ENOUGH_RELEASES:
            continue
        # Years from long ago are no switch to numbering by date, but a given up attempt.
        if major == BY_DATE and max(releases[major])[0] < date.today().year - 1:
            continue
        latest = major
    return (
        max(same_major, key=rank)[1] if same_major else None,
        max(newer[latest], key=rank)[1] if latest != mine.major else None,
    )
