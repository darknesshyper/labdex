"""What is missing to rebuild each host (#229)."""

from homelab import Homelab

from app.core.analysis.runbook import build_runbook, stored_tasks, summary
from app.models import RunbookTask


def _summary(session, lab, host):
    inv = lab.inventory()
    return summary(build_runbook(inv, inv.entities[host.id], stored_tasks(session, host.id)))


def _tick_all(session, lab, host):
    inv = lab.inventory()
    for t in build_runbook(inv, inv.entities[host.id], stored_tasks(session, host.id))["tasks"]:
        session.add(RunbookTask(host_id=host.id, key=t["key"], done=True))
    session.flush()


GUEST = {"settings": {}, "disks": [], "network": {}, "passthrough": {}, "cloud_init": {}}


def _member(session, lab, container, project):
    from app.models import Relation

    session.add(
        Relation(scan_id=lab.scan.id, from_id=container.id, to_id=project.id, type="member_of")
    )
    session.flush()


def test_files_that_could_not_be_read(session):
    lab = Homelab(session)
    host = lab.add("linux_host", "nas")
    docker = lab.add("docker_host", "nas-docker", host)
    web = lab.add("container", "web", docker, compose={"project": "web"})
    files = [{"path": "/srv/web/compose.yaml", "content": None, "error": "not mounted"}]
    _member(session, lab, web, lab.add("compose_project", "web", files=files))
    unit = {"name": "sync.service", "origin": "custom"}
    lab.add("service", "sync", host, unit=unit, files=[])
    lab.add("service", "cron", host, unit={"name": "cron.service", "origin": "package"}, files=[])
    ok = [{"path": "/etc/systemd/system/ok.service", "content": "[Service]\n"}]
    lab.add("service", "ok", host, unit={"name": "ok.service", "origin": "custom"}, files=ok)

    assert _summary(session, lab, host)["gaps"]["files"] == 2
    book = build_runbook(lab.inventory(), host, [])
    [task] = [t for t in book["tasks"] if t["kind"] == "unit_file"]
    assert task["params"] == {"unit": "sync.service"}


def test_guest_without_a_known_backup_and_secrets(session):
    lab = Homelab(session)
    vm = lab.add("vm", "web", guest=GUEST, backup_jobs=[])
    docker = lab.add("docker_host", "web", vm)
    env = {"DB_PASSWORD": "********", "TZ": "UTC"}
    lab.add("container", "db", docker, compose={"project": "x"}, config={"env": env})
    # Besides these only "router and firewall" is open.
    assert _summary(session, lab, vm)["gaps"] == {"files": 0, "backup": 1, "secrets": 1, "other": 1}


def test_a_ticked_task_is_no_gap(session):
    lab = Homelab(session)
    vm = lab.add("vm", "web", guest=GUEST, backup_jobs=[])
    _tick_all(session, lab, vm)
    found = _summary(session, lab, vm)
    assert found["open_tasks"] == sum(found["gaps"].values()) == 0
    assert found["incomplete"] is False


def test_nothing_is_complete_while_a_source_is_missing(session):
    lab = Homelab(session, status="partial", errors=["docker: timed out"])
    vm = lab.add("vm", "web")
    _tick_all(session, lab, vm)
    assert _summary(session, lab, vm)["incomplete"] is True


def test_hosts_with_the_most_gaps_come_first(client):
    books = client.get("/api/runbooks").json()
    assert [b["name"] for b in books] == ["docker-01", "adguard", "nas-backup"]
    assert [b["open_tasks"] for b in books] == [sum(b["gaps"].values()) for b in books]
    docker = books[0]
    assert docker["gaps"]["files"] >= 1 and docker["gaps"]["secrets"] >= 1
