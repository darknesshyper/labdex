"""Which containers run an image that has a newer version (issue #75).

Off unless a Docker source sets `check_updates`. Everything else in Labdex stays in the
homelab; this asks the registries the images come from, after a scan and at most once a day
per image. Their answers are kept in ImageCheck and not in the snapshots: a release of an image
is no change in the homelab, so it must not show up in the changes, the notifications or the
Git export. Nothing is ever pulled or updated.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from datetime import timedelta
from itertools import groupby
from typing import Any

from sqlalchemy import delete
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from app.collectors import get_collector
from app.collectors.demo import DemoRegistry
from app.collectors.image_registry import Registry, RegistryError
from app.collectors.options import parse
from app.config import SourceConfig, settings
from app.core.analysis.inventory import Inventory
from app.core.scan.image_tags import ImageRef, newer_tags, parse_reference, read_version
from app.db import get_engine
from app.kinds import Kind, Rel
from app.models import Entity, ImageCheck, now

log = logging.getLogger("labdex.updates")

CHECK_EVERY = timedelta(hours=20)  # under a day, so a daily scan never comes a minute too early
RETRY_EVERY = timedelta(hours=1)  # after a failure that may pass
FORGET_AFTER = timedelta(days=30)  # an image no container uses any more
STORE_TRIES = 6
THREAD = "image-updates"

_one_run = threading.Lock()


def checked_sources(sources: list[SourceConfig]) -> set[str]:
    """Names of the sources whose images may be looked up. In the demo that is all of them,
    because its registries are made up."""

    def wants(source: SourceConfig) -> bool:
        options = parse(get_collector(source.type).Options, source)
        return getattr(options, "check_updates", False)

    return {s.name for s in sources if s.enabled and (settings.demo or wants(s))}


# -- asking the registries -------------------------------------------------------------
def check_after_scan(session: Session, sources: list[SourceConfig]) -> None:
    """Called after every scan. Failures are logged and never raised: the scan is saved."""
    try:
        session.exec(delete(ImageCheck).where(ImageCheck.tried_at < now() - FORGET_AFTER))
        session.commit()
        names = checked_sources(sources)
        if settings.demo:
            look_up(session, names, DemoRegistry)
        elif names:
            # In the background: some images have tens of thousands of tags to go through.
            threading.Thread(target=_run, args=(names,), name=THREAD, daemon=True).start()
    except Exception:
        log.exception("Could not look for newer images")


def _run(names: set[str]) -> None:
    try:
        with _one_run, Session(get_engine()) as session:
            look_up(session, names, Registry)
    except Exception:
        log.exception("Could not look for newer images")


def checking() -> bool:
    return any(t.name == THREAD for t in threading.enumerate())


def look_up(session: Session, names: set[str], connect: Callable[[str], Registry]) -> None:
    """Ask about the images in the latest scan, except those that were asked about lately."""
    inventory = Inventory(session)
    images = {
        image
        for e in inventory.entities.values()
        if e.kind == Kind.CONTAINER and e.source in names
        if isinstance(image := _image(inventory.attrs(e.id)), ImageRef)
    }
    known = {c.image: c for c in session.exec(select(ImageCheck))}
    due = sorted(i for i in images if _is_due(known.get(str(i))))
    session.rollback()  # the answers can take minutes: do not keep the database waiting
    registries: dict[str, Registry] = {}
    for (host, _), group in groupby(due, key=lambda i: (i.registry, i.repository)):
        if host not in registries:
            registries[host] = connect(host)
        for image, answer in _ask(registries[host], group):
            _store(session, image, answer)
    if due:
        log.info("Asked %d registries about %d images", len(registries), len(due))


def _is_due(check: ImageCheck | None) -> bool:
    if check is None:
        return True
    may_pass = check.error not in (None, "no_access")
    return now() - check.tried_at >= (RETRY_EVERY if may_pass else CHECK_EVERY)


def _ask(registry: Registry, images: Iterator[ImageRef]) -> Iterator[tuple[ImageRef, dict]]:
    """Answers for images of one repository, which share its list of tags."""
    tags: list[str] | None = None
    for image in images:
        try:
            digest = registry.digest(image.repository, image.tag)
            if tags is None and read_version(image.tag):
                tags = registry.tags(image.repository)
        except RegistryError as exc:
            yield image, {"error": exc.code}  # the last answer stays
            continue
        newer, newer_major = newer_tags(image.tag, tags or [])
        yield (
            image,
            {
                "error": None,
                "checked_at": now(),
                "newer": newer,
                "newer_major": newer_major,
                "digest": digest,
            },
        )


def _store(session: Session, image: ImageRef, answer: dict[str, Any]) -> None:
    for _ in range(STORE_TRIES):
        try:
            row = session.get(ImageCheck, str(image)) or ImageCheck(image=str(image))
            row.sqlmodel_update({"tried_at": now(), **answer})
            session.add(row)
            session.commit()
            return
        except OperationalError:  # a scan is being saved; SQLite waited 5 seconds for it
            session.rollback()
    log.warning("Could not store the answer about %s: the database is busy", image)


# -- showing the answers ---------------------------------------------------------------
def image_updates(session: Session, sources: list[SourceConfig]) -> dict[str, Any]:
    """Every container of the latest scan whose image is looked up."""
    names = checked_sources(sources)
    inventory = Inventory(session)
    checks = {c.image: c for c in session.exec(select(ImageCheck))}
    containers = []
    for e in inventory.by_kind_and_name():
        if e.kind != Kind.CONTAINER or e.source not in names:
            continue
        host = next(iter(inventory.targets(e.id, Rel.RUNS_ON)), None)
        containers.append(
            {
                "entity": _ref(e),
                "host": _ref(inventory.entities[host]) if host else None,
                **_compare(inventory.attrs(e.id), checks.get),
            }
        )
    return {
        "enabled": bool(names),
        "checking": checking(),
        "checked_at": max((c["checked_at"] for c in containers if c["checked_at"]), default=None),
        "containers": containers,
    }


def container_update(
    session: Session, entity: Entity, attributes: dict[str, Any], sources: list[SourceConfig]
) -> dict[str, Any] | None:
    """The same for one entity. None if its image is not looked up."""
    if entity.kind != Kind.CONTAINER or entity.source not in checked_sources(sources):
        return None
    return _compare(attributes, lambda image: session.get(ImageCheck, image))


def _ref(e: Entity) -> dict[str, Any]:
    return {"id": e.id, "kind": e.kind, "name": e.name}


def _image(attributes: dict[str, Any]) -> ImageRef | str:
    """What to ask about for a container, or the reason why there is nothing to ask."""
    stored = attributes.get("image") or {}
    image = parse_reference(stored.get("reference") or "")
    if image is None or not image.tag:
        return "no_tag"
    compose = attributes.get("compose") or {}
    project, service = compose.get("project"), compose.get("service")
    inspected = (attributes.get("config") or {}).get("env_filtered")
    if (
        image.registry.partition(":")[0] == "localhost"
        or (inspected and not stored.get("digest"))  # neither pulled nor pushed
        # How Compose names an image that it builds.
        or image.repository in (f"library/{project}-{service}", f"library/{project}_{service}")
    ):
        return "local"
    return image._replace(digest=_digest(stored.get("digest")) or image.digest)


def _digest(repo_digest: str | None) -> str:
    return (repo_digest or "").rpartition("@")[2]  # of traefik@sha256:...


def _compare(
    attributes: dict[str, Any], find: Callable[[str], ImageCheck | None]
) -> dict[str, Any]:
    """What a container runs next to what the registry has. `reason` says why the answer is
    missing or old; the UI translates it."""
    stored = attributes.get("image") or {}
    image = _image(attributes)
    check, running = None, {_digest(d) for d in stored.get("digests") or []}
    if isinstance(image, ImageRef):
        check = find(str(image))
        running |= {image.digest} - {""}
    if isinstance(image, str):
        reason = image
    elif check is None:
        reason = "pending"
    elif check.error:
        reason = check.error
    elif not check.digest and not check.newer and not check.newer_major:
        reason = "tag_gone"
    elif not running and not read_version(image.tag):
        reason = "no_digest"
    else:
        reason = None
    return {
        "image": stored.get("reference") or "",
        "newer": check.newer if check else None,
        "newer_major": check.newer_major if check else None,
        # The tag has moved on to another build than the one Docker pulled.
        "rebuilt": bool(running and check and check.digest and check.digest not in running),
        "checked_at": check.checked_at if check else None,
        "reason": reason,
    }
