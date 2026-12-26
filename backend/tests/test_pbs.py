"""Proxmox Backup Server: reading it, matching backups to guests, hints and runbook (#60)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import select

from app.collectors.base import CollectedEntity, CollectResult
from app.collectors.pbs import PbsCollector, _address, backup_rows, prune_rows
from app.config import SourceConfig
from app.core.analysis.backups import GuestBackups, backup_findings, restore_plan, retention_for
from app.core.analysis.guest import guest_tables
from app.core.analysis.inventory import Inventory
from app.core.analysis.runbook import build_runbook, export_runbooks
from app.core.analysis.security import security_findings
from app.core.scan import run as scan_module
from app.core.scan.backup_links import resolve_backups
from app.core.scan.run import run_scan
from app.models import Change

T0 = 1765000000  # 2025-12-06T05:46:40Z
OPTIONS = {"host": "10.0.10.61", "user": "labdex@pbs", "token_name": "t", "token_value": "x"}
SOURCE = SourceConfig(name="pbs", type="proxmox_backup", options=OPTIONS)


def snap(kind="vm", id="101", time=T0, state=None, **extra):
    s = {
        "backup-type": kind,
        "backup-id": id,
        "backup-time": time,
        "comment": "docker-01",
        "size": 1000,
        "protected": False,
        "owner": "root@pam!pve",
        "files": [{"filename": "index.json.blob", "crypt-mode": "none", "size": 1}],
        **extra,
    }
    if state:
        s["verification"] = {"state": state, "upid": "UPID:pbs:..."}
    return s


class _Api:
    """Stand-in for proxmoxer that records the paths it was asked for. A route with a namespace
    is written as `path?ns=name`."""

    def __init__(self, routes, path=()):
        self.routes, self.path = routes, path

    def __getattr__(self, name):
        return _Api(self.routes, (*self.path, name))

    def __call__(self, part):
        return _Api(self.routes, (*self.path, part))

    def get(self, **params):
        path = "/".join(self.path) + "".join(f"?{k}={v}" for k, v in params.items())
        value = self.routes[path]
        if isinstance(value, Exception):
            raise value
        return value


ROUTES = {
    "admin/datastore": [{"store": "tank", "comment": "Nightly, password=hunter2"}],
    "config/prune": [
        {"id": "p1", "store": "tank", "schedule": "daily", "keep-daily": 7, "keep-weekly": 4},
        {"id": "p2", "store": "other", "schedule": "daily", "keep-last": 1},
    ],
    "config/verify": [{"id": "v1", "store": "tank", "schedule": "sat 05:00"}],
    "config/datastore": [{"name": "tank", "path": "/mnt/tank", "gc-schedule": "daily"}],
    "admin/datastore/tank/status": {"total": 100 * 2**30, "used": 50 * 2**30, "avail": 1},
    "admin/datastore/tank/namespace": [{"ns": ""}, {"ns": "prod"}],
    "admin/datastore/tank/snapshots": [snap(), snap(time=T0 + 86400)],
    "admin/datastore/tank/snapshots?ns=prod": [snap("ct", "102", comment="adguard")],
}


def collect(monkeypatch, **changes):
    routes = {**ROUTES, **changes.pop("routes", {})}
    monkeypatch.setattr(PbsCollector, "_api", lambda self, o: _Api(routes))
    return PbsCollector().collect(SOURCE)


def test_collect_reads_datastores_with_all_namespaces(monkeypatch):
    (store,) = collect(monkeypatch).entities
    a = store.attributes
    assert (store.kind, store.name) == ("backup_store", "tank")
    assert (a["address"], a["path"], a["used_gb"], a["total_gb"]) == (
        "10.0.10.61", "/mnt/tank", 50, 100,
    )  # fmt: skip
    assert [b["name"] for b in a["backups"]] == ["vm/101", "prod/ct/102"]
    assert a["backups"][0]["backup_count"] == 2
    assert a["backups"][0]["last_backup_on"] == "2025-12-07T05:46:40Z"
    assert [(j["name"], j["keeps"]) for j in a["prune_jobs"]] == [("p1", "7 daily, 4 weekly")]
    assert [j["name"] for j in a["verify_jobs"]] == ["v1"]
    assert "unreadable" not in a
    assert "hunter2" not in str(a)


def test_empty_datastore_list_is_a_permission_error(monkeypatch):
    with pytest.raises(PermissionError, match="DatastoreAudit"):
        collect(monkeypatch, routes={"admin/datastore": []})


def test_unreadable_parts_are_named_and_do_not_fail_the_source(monkeypatch):
    denied = RuntimeError("403 Forbidden")
    (store,) = collect(
        monkeypatch,
        routes={"config/prune": denied, "admin/datastore/tank/snapshots?ns=prod": denied},
    ).entities
    assert store.attributes["unreadable"] == ["prune_jobs", "backups"]
    assert store.attributes["prune_jobs"] is None  # unknown, not "none"
    assert [b["name"] for b in store.attributes["backups"]] == ["vm/101"]


def test_a_server_whose_backups_are_all_unreadable_fails(monkeypatch):
    with pytest.raises(RuntimeError, match="maintenance"):
        collect(
            monkeypatch,
            routes={"admin/datastore/tank/namespace": RuntimeError("in offline maintenance")},
        )


def test_running_backup_does_not_count_and_failed_one_is_not_restored():
    (row,) = backup_rows(
        "",
        [
            snap(time=T0, state="ok"),
            snap(time=T0 + 100, state="failed"),
            snap(time=T0 + 200, size=None),  # still running
        ],
    )
    assert row["backup_count"] == 2
    assert row["last_backup_on"] == "2025-12-06T05:48:20Z"
    assert row["verify_state"] == "failed"
    assert row["restore_on"] == "2025-12-06T05:46:40Z"


def test_encryption_and_comment():
    files = [{"filename": "a", "crypt-mode": "encrypt"}, {"filename": "b", "crypt-mode": "none"}]
    (row,) = backup_rows("", [snap(files=files, comment="token=abc123")])
    assert row["encrypted"] is True
    assert "abc123" not in row["comment"]


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("10.0.10.61", "10.0.10.61"),
        ("10.0.10.61:8007", "10.0.10.61"),
        ("[fd00::1]:8007", "fd00::1"),
        ("fd00::1", "fd00::1"),
    ],
)
def test_address(host, expected):
    assert _address(host) == expected


def test_retention_follows_namespace_depth_and_disabled_jobs():
    jobs = [
        {"id": "root", "store": "tank", "keep-daily": 7, "max-depth": 0},
        {"id": "prod", "store": "tank", "ns": "prod", "keep-weekly": 4},
        {"id": "off", "store": "tank", "keep-yearly": 9, "disable": True},
    ]
    attrs = {"prune_jobs": prune_rows("tank", jobs, {})}
    assert retention_for(attrs, "") == "7 daily"
    assert retention_for(attrs, "prod/db") == "4 weekly"
    assert retention_for(attrs, "production") is None


def test_retention_set_on_the_datastore_of_an_old_server():
    config = {"prune-schedule": "daily", "keep-last": 3}
    assert retention_for({"prune_jobs": prune_rows("tank", [], config)}, "") == "3 last"


# -- matching --------------------------------------------------------------------------
def guest(vmid, name, kind="vm", **attributes):
    return CollectedEntity(kind, vmid, name, {"vmid": int(vmid), **attributes})


def store(*rows, name="tank", **attributes):
    return CollectedEntity("backup_store", name, name, {"backups": list(rows), **attributes})


def row(name="vm/101", days=1, **extra):
    when = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "name": name, "comment": None, "last_backup_on": when, "restore_on": when,
        "verify_state": "ok", "backup_count": 1, "backup_bytes": 1, "encrypted": False, **extra,
    }  # fmt: skip


def test_links_guests_by_vmid_and_kind_and_the_server_by_address():
    links = resolve_backups(
        [
            ("pve", guest("101", "a")),
            ("pve", guest("102", "b", "lxc")),
            ("pve", guest("103", "pbs", ips=["10.0.10.61"])),
            ("pbs", store(row("vm/101"), row("prod/ct/102"), row("vm/102"), address="10.0.10.61")),
        ]
    )
    s = ("pbs", "backup_store", "tank")
    assert links == [
        (s, ("pve", "vm", "103"), "runs_on"),
        (s, ("pve", "vm", "101"), "backs_up"),
        (s, ("pve", "lxc", "102"), "backs_up"),
    ]


@pytest.mark.parametrize(("comment", "linked"), [("b", ["two"]), (None, []), ("c", [])])
def test_shared_vmid_needs_the_guest_name_in_the_comment(comment, linked):
    links = resolve_backups(
        [
            ("one", guest("101", "a")),
            ("two", guest("101", "b")),
            ("pbs", store(row(comment=comment))),
        ]
    )
    assert [target[0] for _, target, _ in links] == linked


# -- scans, hints and runbooks ---------------------------------------------------------
class _Lab:
    """Fake sources whose answer a test can change between scans."""

    def __init__(self, monkeypatch, session):
        self.session, self.answers = session, {}
        monkeypatch.setattr(scan_module, "get_collector", lambda type_: self)

    def collect(self, source):
        answer = self.answers[source.name]
        if isinstance(answer, Exception):
            raise answer
        return CollectResult(entities=answer)

    def scan(self, **answers):
        self.answers |= answers
        sources = [SourceConfig(name=n, type="fake", options={}) for n in self.answers]
        return run_scan(self.session, sources)

    def hints(self):
        return {(f["entity"]["name"], f["kind"]) for f in security_findings(self.session)}

    def book(self, name="a"):
        inv = Inventory(self.session)
        return build_runbook(inv, next(h for h in inv.hosts() if h.name == name), [])


@pytest.fixture
def lab(monkeypatch, session):
    return _Lab(monkeypatch, session)


DETAILS = {"settings": {}, "disks": [], "network": {}, "passthrough": {}, "cloud_init": {}}
JOB = {"id": "n", "enabled": True, "certain": True, "storage": "pbs"}


def test_hints_for_missing_old_and_failed_backups(lab):
    lab.scan(
        pve=[
            guest("101", "fresh"),
            guest("102", "old"),
            guest("103", "none"),
            guest("104", "job", backup_jobs=[JOB]),
            guest("105", "failed"),
        ],
        pbs=[
            store(row("vm/101"), row("vm/102", days=30), row("vm/105", verify_state="failed")),
        ],
    )
    assert lab.hints() == {
        ("old", "old_backup"),
        ("none", "no_backup"),
        ("job", "backup_not_on_server"),
        ("failed", "backup_verify_failed"),
    }
    one = Inventory(lab.session).by_kind_and_name()
    old = next(e for e in one if e.name == "old")
    assert [f["kind"] for f in security_findings(lab.session, old.id)] == ["old_backup"]


def test_no_hints_without_a_backup_server(lab):
    lab.scan(pve=[guest("101", "a")])
    assert lab.hints() == set()


def test_missing_backups_are_not_claimed_when_some_could_not_be_read(lab):
    lab.scan(pve=[guest("101", "a")], pbs=[store(unreadable=["backups"])])
    assert lab.hints() == set()
    # A second backup server that fails may hold the backup.
    lab.scan(pbs=[store()], pbs2=[store(row(), name="second")])
    assert lab.hints() == set()
    lab.scan(pbs2=RuntimeError("down"))
    assert lab.hints() == set()


def test_missing_backups_are_not_claimed_when_a_source_was_never_read(lab):
    lab.scan(pve=[guest("101", "a")], pbs=[store()], pbs2=RuntimeError("down"))
    assert lab.hints() == set()
    lab.scan(pbs2=[store(name="second")])
    assert lab.hints() == {("a", "no_backup")}


@pytest.mark.parametrize(
    ("backups", "title", "note"),
    [
        (
            store(row(), unreadable=["backups"]),
            "Backups on the backup server (may be incomplete)",
            "",
        ),
        (store(unreadable=["backups"]), "Backups on the backup server", "could not read every"),
        (store(), "Backups on the backup server", "has no backup"),
    ],
)
def test_exports_say_when_the_backup_list_is_empty_or_incomplete(lab, backups, title, note):
    lab.scan(pve=[guest("101", "a", guest=DETAILS)], pbs=[backups])
    rows = dict(guest_tables(lab.book()["guest"]))[title]
    assert note in rows[0].get("note", "")


def test_unclear_owner_is_not_reported_as_missing(lab):
    lab.scan(one=[guest("101", "a")], two=[guest("101", "b")], pbs=[store(row())])
    assert lab.hints() == set()


def test_week_old_backup_is_fine():
    now = datetime.now(UTC)
    assert backup_findings(GuestBackups([row(days=7)]), None, now) == []


def test_new_backup_is_not_a_change_but_a_new_group_is(lab, session):
    lab.scan(pve=[guest("101", "a")], pbs=[store(row(days=2), used_gb=1.0)])
    scan = lab.scan(pbs=[store(row(days=1, backup_count=2), used_gb=2.0)])
    assert session.exec(select(Change).where(Change.scan_id == scan.id)).all() == []
    inv = Inventory(session)
    stored = next(inv.attrs(e.id) for e in inv.entities.values() if e.kind == "backup_store")
    assert stored["used_gb"] == 2.0  # stored all the same
    scan = lab.scan(pbs=[store(row(days=1), row("vm/200"))])
    (change,) = session.exec(select(Change).where(Change.scan_id == scan.id)).all()
    assert list(change.diff) == ["backups"] or list(change.diff) == ["backups[vm/200]"]


def test_runbook_restores_the_newest_usable_backup(lab):
    rows = [row(days=3), row("offsite/vm/101", days=1, encrypted=True)]
    lab.scan(pve=[guest("101", "a", guest=DETAILS)], pbs=[store(*rows)])
    book = lab.book()
    restore = book["guest"]["pbs"]["restore"]
    when = rows[1]["restore_on"]
    assert restore["command"] == f"qmrestore <pbs-storage>:backup/vm/101/{when} 101"
    assert restore["namespace"] == "offsite"
    kinds = {t["kind"] for t in book["tasks"]}
    assert "backup_key" in kinds
    assert "proxmox_backup" not in kinds  # a recent backup answers that question


def test_runbook_still_asks_for_a_backup_when_the_last_one_is_old(lab):
    lab.scan(pve=[guest("101", "a", guest=DETAILS)], pbs=[store(row(days=30))])
    assert "proxmox_backup" in {t["kind"] for t in lab.book()["tasks"]}


def test_lxc_restore_names_the_storage_of_its_root_disk():
    r = {**row("ct/102"), "datastore": "tank", "namespace": ""}
    disks = [{"key": "rootfs", "storage": "local-lvm"}]
    command = restore_plan("lxc", "102", GuestBackups([r]), disks)["command"]
    assert command.startswith("pct restore 102 <pbs-storage>:backup/ct/102/")
    assert command.endswith(" --storage local-lvm")


def test_no_restore_command_when_every_backup_failed():
    r = {**row(restore_on=None), "datastore": "tank", "namespace": ""}
    assert restore_plan("vm", "101", GuestBackups([r]), []) is None


def test_runbook_with_restore_step_is_kept_while_the_backup_server_is_down(lab, session):
    lab.scan(pve=[guest("101", "a", guest=DETAILS)], pbs=[store(row())])
    lab.scan(pbs=RuntimeError("down"))
    (book,) = export_runbooks(session)
    assert book["kept_from"]["failed"] == ["pbs"]
    assert book["guest"]["pbs"]["restore"]


def test_runbook_without_a_backup_is_kept_too_while_the_server_is_down(lab, session):
    lab.scan(pve=[guest("101", "a", guest=DETAILS)], pbs=[store()])
    lab.scan(pbs=RuntimeError("down"))
    (book,) = export_runbooks(session)
    assert book["kept_from"]["failed"] == ["pbs"]
    assert book["guest"]["pbs"] == {"backups": [], "incomplete": False, "restore": None}


def test_hint_does_not_claim_anything_about_unreadable_jobs(lab, session):
    lab.scan(pve=[guest("101", "a", backup_jobs=None)], pbs=[store()])
    (hint,) = security_findings(session)
    assert hint["kind"] == "no_backup"
    assert "job" not in hint["text"]


def test_demo_exports_show_the_restore_step(client):
    html = client.get("/api/export/handbook.html").text
    assert "Restore from backup" in html
    assert "qmrestore &lt;pbs-storage&gt;:backup/vm/101/" in html
