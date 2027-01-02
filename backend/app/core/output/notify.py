"""Tell the user about changes after a scan (issue #62): ntfy, Gotify, Discord, Slack or a
plain webhook, set under `notify:` in config.yaml.

Messages name what changed and which fields, never the old or new value. A security hint says
what it is about, such as the open port or the image, in the words of the security page. The
address of a target can be a secret itself (Discord, Slack), so it is never logged or shown.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Callable
from typing import Any

import requests
from sqlmodel import Session, func, select

from app.config import NotifyConfig, NotifyTarget
from app.core.analysis.security import SEVERITY_ORDER, security_findings
from app.masking import mask_url_credentials
from app.models import Change, Entity, EntitySnapshot, Scan

log = logging.getLogger("labdex.notify")

TIMEOUT = 10
MAX_LINES = 20  # changes and hints named in a message; the rest is only counted
MAX_FIELDS = 3
MAX_TEXT = {"ntfy": 3800, "discord": 1900}  # ntfy: 4096 bytes, Discord: 2000 characters
SIGN = {"added": "+", "removed": "-", "modified": "~"}


def notify_after_scan(
    session: Session, scan: Scan, load_config: Callable[[], NotifyConfig | None]
) -> None:
    """Called after every scan. Failures are logged and never raised: the scan is saved."""
    try:
        config = load_config()
        if config is None or not config.targets:
            return
        report = build_report(session, scan, config.link)
        if report is None:
            return
        if jobs := [(t, r) for t in config.targets if (r := for_target(report, t))]:
            # In the background: a target that does not answer must not hold up the scan.
            threading.Thread(target=_send_all, args=(jobs,), daemon=True).start()
    except Exception:
        log.exception("Could not send the notifications")


def _send_all(jobs: list[tuple[NotifyTarget, dict[str, Any]]]) -> None:
    for target, report in jobs:
        if error := send(target, report):
            log.warning("Notification to %s failed: %s", target.label, error)


# -- what happened ---------------------------------------------------------------------
def build_report(session: Session, scan: Scan, link: str | None) -> dict[str, Any] | None:
    """Changes and new security hints of a scan; None for the first scan, where everything
    would be new."""
    if session.exec(select(Scan.id).where(Scan.id < scan.id).limit(1)).first() is None:
        return None
    base = link.rstrip("/") if link else None

    def entity(e: dict[str, Any]) -> dict[str, Any]:
        url = f"{base}/entity/?id={e['id']}" if base else None
        return {**e, "name": mask_url_credentials(e["name"]), "url": url}

    rows = session.exec(select(Change, Entity).join(Entity).where(Change.scan_id == scan.id))
    changes = [
        {
            "kind": c.kind,
            "entity": entity({"id": e.id, "kind": e.kind, "name": e.name}),
            "fields": _field_names(c.diff or {}),
        }
        for c, e in rows
    ]
    order = list(SIGN)
    changes.sort(key=lambda c: (order.index(c["kind"]), c["entity"]["kind"], c["entity"]["name"]))
    return {
        "scan_id": scan.id,
        "status": scan.status,
        "url": f"{base}/changes/?scan={scan.id}" if base else None,
        "changes": changes,
        "findings": [
            {
                "severity": f["severity"],
                "kind": f["kind"],
                "text": mask_url_credentials(f["text"]),
                "entity": entity(f["entity"]),
            }
            for f in new_findings(session, scan)
        ],
    }


def _field_names(diff: dict[str, Any]) -> list[str]:
    """The changed fields without values. The diff names an item of a list by its path, URL or
    port, as in `upstreams[http://10.0.0.5:8080].host`, so everything from there on is cut."""
    return sorted({mask_url_credentials(path.split("[", 1)[0]) for path in diff})


def new_findings(session: Session, scan: Scan) -> list[dict[str, Any]]:
    """Security hints of this scan that an entity did not have when it was last seen before,
    without accepted ones."""
    current = [f for f in security_findings(session, scan=scan) if not f["accepted"]]
    ids = {f["entity"]["id"] for f in current}
    last_seen = dict(
        session.exec(
            select(EntitySnapshot.entity_id, func.max(EntitySnapshot.scan_id))
            .where(EntitySnapshot.scan_id < scan.id, EntitySnapshot.entity_id.in_(ids))
            .group_by(EntitySnapshot.entity_id)
        ).all()
    )
    before = {
        scan_id: {_key(f) for f in security_findings(session, scan=session.get(Scan, scan_id))}
        for scan_id in set(last_seen.values())
    }
    return [f for f in current if _key(f) not in before.get(last_seen.get(f["entity"]["id"]), ())]


def _key(finding: dict[str, Any]) -> tuple[Any, ...]:
    return finding["entity"]["id"], finding["kind"], str(sorted(finding["params"].items()))


def for_target(report: dict[str, Any], target: NotifyTarget) -> dict[str, Any] | None:
    """The part of the report this target asked for; None if nothing is left."""
    changes = [
        c
        for c in report["changes"]
        if "changes" in target.events and (not target.kinds or c["entity"]["kind"] in target.kinds)
    ]
    findings = [
        f
        for f in report["findings"]
        if "security" in target.events
        and SEVERITY_ORDER[f["severity"]] <= SEVERITY_ORDER[target.min_severity]
        and (not target.kinds or f["entity"]["kind"] in target.kinds)
    ]
    if not changes and not findings:
        return None
    return {**report, "changes": changes, "findings": findings}


# -- how it is said --------------------------------------------------------------------
def title(report: dict[str, Any]) -> str:
    if report.get("test"):
        return "Labdex: test message"
    counts = Counter(c["kind"] for c in report["changes"])
    parts = [f"{counts[k]} {k}" for k in SIGN if counts[k]]
    if n := len(report["findings"]):
        parts.append(f"{n} new security hint{'s' if n > 1 else ''}")
    return f"Labdex: {', '.join(parts)}"


def body(report: dict[str, Any], limit: int | None = None, link: bool = False) -> str:
    """One line per hint and change, cut to MAX_LINES lines and `limit` bytes."""
    lines = [f"! {f['severity']}: {f['entity']['name']}: {f['text']}" for f in report["findings"]]
    for c in report["changes"]:
        line = f"{SIGN[c['kind']]} {c['entity']['kind'].replace('_', ' ')} {c['entity']['name']}"
        if fields := c["fields"]:
            more = f", +{len(fields) - MAX_FIELDS} more" if len(fields) > MAX_FIELDS else ""
            line += f" ({', '.join(fields[:MAX_FIELDS])}{more})"
        lines.append(line)
    tail = []
    if report["status"] == "partial":
        tail.append("Some sources could not be read in this scan.")
    if link and report["url"]:
        tail.append(report["url"])
    shown = min(len(lines), MAX_LINES)
    while True:
        rest = [f"… and {len(lines) - shown} more"] if shown < len(lines) else []
        text = "\n".join([*lines[:shown], *rest, *tail])
        if shown == 0 or limit is None or len(text.encode()) <= limit:
            return text
        shown -= 1


def _slack(text: str) -> str:
    # Slack reads <...> as links and mentions such as <!channel>.
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def request_for(target: NotifyTarget, report: dict[str, Any]) -> dict[str, Any]:
    """The arguments of `requests.post` for this kind of target."""
    url, head = target.url, title(report)
    auth = {"Authorization": f"Bearer {target.token}"} if target.token else {}
    text = body(report, MAX_TEXT.get(target.type), link=target.type in ("discord", "slack"))
    if target.type == "ntfy":
        headers = {**auth, "Title": head, "Tags": "house"}
        if report["url"]:
            headers["Click"] = report["url"]
        return {"url": url, "data": text.encode(), "headers": headers}
    if target.type == "gotify":
        message: dict[str, Any] = {"title": head, "message": text, "priority": 5}
        if report["url"]:
            message["extras"] = {"client::notification": {"click": {"url": report["url"]}}}
        return {
            "url": f"{url.rstrip('/')}/message",
            "json": message,
            "headers": {"X-Gotify-Key": target.token or ""},
        }
    if target.type == "discord":
        # No mentions: a container called "@everyone" must not ping anyone.
        content = f"**{head}**\n{text}"
        return {"url": url, "json": {"content": content, "allowed_mentions": {"parse": []}}}
    if target.type == "slack":
        return {"url": url, "json": {"text": f"*{_slack(head)}*\n{_slack(text)}"}}
    return {"url": url, "json": {"title": head, "text": text, **report}, "headers": auth}


def send(target: NotifyTarget, report: dict[str, Any]) -> str | None:
    """Send one message. Returns what went wrong, without the address: it may be a secret."""
    try:
        response = requests.post(
            **request_for(target, report),
            timeout=TIMEOUT,
            verify=target.verify_ssl,
            allow_redirects=False,  # a token must not follow to another host
        )
    except requests.exceptions.SSLError:
        return "TLS certificate not accepted"
    except requests.exceptions.Timeout:
        return "No answer in time"
    except requests.exceptions.ConnectionError:
        return "Connection failed"
    except (requests.exceptions.RequestException, ValueError) as exc:
        return exc.__class__.__name__
    if response.is_redirect:
        return f"HTTP {response.status_code}: redirected, enter the final address"
    return None if 200 <= response.status_code < 300 else f"HTTP {response.status_code}"


def describe(target: NotifyTarget) -> dict[str, Any]:
    """What the UI may know about a target: not its address, which is the secret for Discord
    and Slack."""
    return {"name": target.label, "type": target.type, "events": target.events}


def test_targets(config: NotifyConfig) -> list[dict[str, Any]]:
    """Send a made-up message to every target and say how it went, next to what was tested:
    config.yaml may have changed since the page showed the targets."""
    base = config.link.rstrip("/") if config.link else None
    report = {
        "scan_id": None,
        "status": "ok",
        "url": f"{base}/changes/" if base else None,
        "changes": [
            {
                "kind": "modified",
                "entity": {"id": None, "kind": "container", "name": "example", "url": None},
                "fields": ["image.reference"],
            }
        ],
        "findings": [],
        "test": True,
    }
    return [{**describe(t), "error": send(t, report)} for t in config.targets]
