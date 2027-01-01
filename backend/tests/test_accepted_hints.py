"""Security hints that are on purpose (#231)."""

import pytest
from test_notify import scan_of  # noqa: F401 - a fixture

from app.core.analysis.security import hint_key, security_findings
from app.core.output.notify import new_findings
from app.models import AcceptedHint


def _of(client, kind):
    return next(f for f in client.get("/api/security").json() if f["kind"] == kind)


def _accept(client, finding, reason="", method="PUT"):
    url = f"/api/entities/{finding['entity']['id']}/accepted-hints"
    if method == "DELETE":
        return client.delete(url, params={"key": finding["key"]})
    return client.put(url, json={"key": finding["key"], "reason": reason})


def test_accept_with_a_reason_and_undo(client):
    finding = _of(client, "proxy_bypass")
    assert finding["accepted"] is None

    answer = _accept(client, finding, "  Needed by the phone app  ")
    assert answer.status_code == 200
    assert answer.json()["accepted"]["reason"] == "Needed by the phone app"
    assert answer.json()["key"] == finding["key"]
    # Still there, on both pages, but marked. Nothing else is.
    findings = client.get("/api/security").json()
    assert [f["key"] for f in findings if f["accepted"]] == [finding["key"]]
    detail = client.get(f"/api/entities/{finding['entity']['id']}").json()
    assert [f["key"] for f in detail["findings"] if f["accepted"]] == [finding["key"]]

    assert _accept(client, finding, "").json()["accepted"]["reason"] == ""  # a new reason

    assert _accept(client, finding, method="DELETE").json()["accepted"] is None
    assert _of(client, "proxy_bypass")["accepted"] is None
    assert _accept(client, finding, method="DELETE").status_code == 200  # already undone


def test_only_hints_of_the_latest_scan(client):
    finding = _of(client, "proxy_bypass")
    assert _accept(client, {**finding, "key": "privileged"}).status_code == 404
    other = _of(client, "no_backup")
    assert _accept(client, {**finding, "entity": other["entity"]}).status_code == 404
    assert _accept(client, {**finding, "entity": {"id": 99999}}).status_code == 404
    assert _accept(client, finding, "x" * 1001).status_code == 422


@pytest.mark.parametrize(
    ("kind", "before", "after", "same"),
    [
        ("privileged", {}, {}, True),
        # These dates move on by themselves.
        ("old_image", {"date": "2020-01-01"}, {"date": "2021-01-01"}, True),
        ("old_backup", {"date": "2026-01-01"}, {"date": "2026-02-01"}, True),
        # Another folder, port or certificate is another thing to look at.
        ("open_port", {"ports": "8080"}, {"ports": "22, 8080"}, False),
        ("sensitive_mount", {"source": "/etc", "target": "/a"}, {"source": "/", "target": "/a"}, 0),
        ("certificate_expires", {"date": "2026-01-01"}, {"date": "2027-01-01"}, False),
        ("backup_verify_failed", {"date": "2026-01-01"}, {"date": "2026-02-01"}, False),
    ],
)
def test_what_counts_as_the_same_hint(kind, before, after, same):
    assert (hint_key(kind, before) == hint_key(kind, after)) is bool(same)


def _container(privileged=False):
    def edit(by_id, _data):
        attributes = by_id["immich-server"]["attributes"]
        if privileged:
            attributes["runtime"] = {**(attributes.get("runtime") or {}), "privileged": True}
        attributes["image"] = {**attributes["image"], "digest": "recreated"}

    return edit


def test_survives_the_next_scan_and_a_new_kind_is_shown(session, scan_of):  # noqa: F811
    scan_of(_container(privileged=True))
    finding = next(f for f in security_findings(session) if f["kind"] == "privileged")
    session.add(AcceptedHint(entity_id=finding["entity"]["id"], key=finding["key"], reason="ok"))
    session.commit()

    def both(by_id, data):
        _container(privileged=True)(by_id, data)
        by_id["immich-server"]["attributes"]["network"]["networks"] = ["host"]

    scan_of(both)
    of_container = {
        f["kind"]: bool(f["accepted"]) for f in security_findings(session, finding["entity"]["id"])
    }
    assert of_container["privileged"] is True
    assert of_container["host_network"] is False


def test_an_accepted_hint_that_comes_back_sends_nothing(session, scan_of):  # noqa: F811
    scan_of(_container(privileged=True))
    finding = next(f for f in security_findings(session) if f["kind"] == "privileged")
    session.add(AcceptedHint(entity_id=finding["entity"]["id"], key=finding["key"]))
    session.commit()
    scan_of()
    again = scan_of(_container(privileged=True))
    assert "privileged" not in {f["kind"] for f in new_findings(session, again)}

    session.delete(session.get(AcceptedHint, (finding["entity"]["id"], finding["key"])))
    session.commit()
    assert "privileged" in {f["kind"] for f in new_findings(session, again)}
