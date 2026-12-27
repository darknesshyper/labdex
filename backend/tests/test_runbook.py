def _book(client, name):
    books = client.get("/api/runbooks").json()
    host = next(b for b in books if b["name"] == name)
    return client.get(f"/api/runbooks/{host['id']}").json()


def test_runbook_hosts(client):
    names = sorted(b["name"] for b in client.get("/api/runbooks").json())
    # docker-01 (Docker host) and adguard (Linux host) run on guests and are merged into them.
    assert names == ["adguard", "docker-01", "nas-backup"]


def test_runbook_content(client):
    book = _book(client, "docker-01")
    assert book["machine"]["node"] == "pve1"
    assert book["machine"]["docker_version"] == "27.4.0"
    assert [s["name"] for s in book["steps"]] == ["immich", "proxy", "vaultwarden"]
    sources = {b["source"] for b in book["backup"]}
    assert sources == {"immich_pgdata", "/srv/photos", "/srv/traefik", "/srv/vaultwarden"}
    assert "/var/run/docker.sock" not in sources
    assert {r["domain"] for r in book["routes"]} == {"photos.home.example", "vault.home.example"}
    params = [(t["kind"], t["params"]) for t in book["tasks"]]
    assert ("secret", {"var": "DB_PASSWORD", "container": "immich-server"}) in params
    assert ("compose_file", {"path": "/srv/proxy/compose.yaml", "project": "proxy"}) in params
    immich = next(s for s in book["steps"] if s["name"] == "immich")
    assert immich["command"] == (
        "cd /srv/immich && docker compose -p immich -f /srv/immich/compose.yaml up -d"
    )

    adguard = _book(client, "adguard")
    assert adguard["packages"] == ["curl", "sudo", "unattended-upgrades"]
    assert [s["unit"] for s in adguard["steps"]] == ["AdGuardHome.service"]  # not ssh (package)
    assert any(t["kind"] == "service_files" for t in adguard["tasks"])


def test_start_order_follows_cross_project_dependencies(session):
    from app.core.analysis.inventory import Inventory
    from app.core.analysis.runbook import _start_order
    from app.models import Entity, EntitySnapshot, Relation, Scan

    scan = Scan(status="ok")
    session.add(scan)
    session.commit()

    def entity(kind, name):
        e = Entity(source="t", kind=kind, external_id=name, name=name, last_seen_scan=scan.id)
        session.add(e)
        session.commit()
        session.add(EntitySnapshot(entity_id=e.id, scan_id=scan.id, attributes={}, hash=""))
        session.commit()
        return e

    app_p, db_p = entity("compose_project", "app"), entity("compose_project", "zdb")
    app_c, db_c = entity("container", "app"), entity("container", "db")
    for f, t, rel in [
        (app_c, app_p, "member_of"),
        (db_c, db_p, "member_of"),
        (app_c, db_c, "depends_on"),
    ]:
        session.add(Relation(scan_id=scan.id, from_id=f.id, to_id=t.id, type=rel))
    session.commit()
    order = _start_order(Inventory(session), [app_p, db_p])
    assert [p.name for p in order] == ["zdb", "app"]


def test_tasks_survive_scans_and_custom_tasks(client):
    book = _book(client, "docker-01")
    host = book["host"]["id"]
    key = next(
        t["key"]
        for t in book["tasks"]
        if t["kind"] == "secret" and t["params"]["var"] == "ADMIN_TOKEN"
    )
    r = client.put(f"/api/runbooks/{host}/tasks", json={"key": key, "done": True})
    assert next(t for t in r.json()["tasks"] if t["key"] == key)["done"] is True

    r = client.put(f"/api/runbooks/{host}/tasks", json={"text": "Flash the UPS firmware"})
    custom = next(t for t in r.json()["tasks"] if t["custom"])
    assert custom["text"] == "Flash the UPS firmware"

    client.post("/api/scans")
    book = _book(client, "docker-01")
    assert next(t for t in book["tasks"] if t["key"] == key)["done"] is True
    assert any(t["key"] == custom["key"] for t in book["tasks"])

    r = client.delete(f"/api/runbooks/{host}/tasks", params={"key": custom["key"]})
    assert all(not t["custom"] for t in r.json()["tasks"])
    assert client.delete(f"/api/runbooks/{host}/tasks", params={"key": key}).status_code == 404
    assert (
        client.put(f"/api/runbooks/{host}/tasks", json={"key": "nope", "done": True}).status_code
        == 404
    )


def test_runbook_in_export(client):
    files = client.get("/api/export.zip")
    assert files.status_code == 200
    import io
    import zipfile

    z = zipfile.ZipFile(io.BytesIO(files.content))
    book = z.read("labdex/runbook/docker-01.md").decode()
    assert "cd /srv/immich && docker compose -p immich -f /srv/immich/compose.yaml up -d" in book
    assert "- [ ] Store ADMIN_TOKEN of vaultwarden" in book
    assert "runbook/docker-01.md" in z.read("labdex/README.md").decode()
    assert "## Recreate the VM in Proxmox" in book and "qm create 101" in book
    assert "| nightly | 02:00 | pbs |" in book
    handbook = z.read("labdex/handbook.html").decode()
    assert "Recreate the LXC in Proxmox" in handbook and "pct create 102" in handbook


def test_commands_are_quoted_and_secrets_masked():
    from app.core.analysis.runbook import _masked_files, compose_command

    step = {
        "name": "my app",
        "working_dir": "/srv/my app; rm -rf ~",
        "files": [{"path": "/srv/my app/stack.yml"}, {"path": "/srv/my app/stack.override.yml"}],
    }
    assert compose_command(step) == (
        "cd '/srv/my app; rm -rf ~' && docker compose -p 'my app' "
        "-f '/srv/my app/stack.yml' -f '/srv/my app/stack.override.yml' up -d"
    )
    files = _masked_files([{"path": "x.service", "content": "ExecStart=/opt/x --password=CANARY"}])
    assert "CANARY" not in files[0]["content"]


def test_paths_match_on_folder_boundaries():
    from app.core.analysis.runbook import _is_data_path, _is_package_dir

    assert not _is_data_path("/sys") and not _is_data_path("/sys/fs/cgroup")
    assert _is_data_path("/sysdata") and _is_data_path("/device-data")
    assert not _is_data_path("/etc/localtime") and _is_data_path("/etc/localtime-backup")
    assert _is_package_dir("/usr/bin") and not _is_package_dir("/usr/local/bin")


def test_docker_on_linux_on_vm_is_not_its_own_host(session):
    from app.core.analysis.inventory import Inventory
    from app.models import Entity, EntitySnapshot, Relation, Scan

    scan = Scan(status="ok")
    session.add(scan)
    session.flush()
    ents = {}
    for kind, name in [
        ("vm", "vm1"),
        ("linux_host", "vm1"),
        ("docker_host", "vm1"),
        ("docker_host", "standalone"),
    ]:
        e = Entity(
            source="s",
            kind=kind,
            external_id=f"{kind}/{name}",
            name=name,
            first_seen_scan=scan.id,
            last_seen_scan=scan.id,
        )
        session.add(e)
        session.flush()
        session.add(EntitySnapshot(scan_id=scan.id, entity_id=e.id, attributes={}, hash="x"))
        ents[(kind, name)] = e
    session.add(
        Relation(
            scan_id=scan.id,
            from_id=ents["linux_host", "vm1"].id,
            to_id=ents["vm", "vm1"].id,
            type="runs_on",
        )
    )
    session.add(
        Relation(
            scan_id=scan.id,
            from_id=ents["docker_host", "vm1"].id,
            to_id=ents["linux_host", "vm1"].id,
            type="runs_on",
        )
    )
    session.commit()
    hosts = [(h.kind, h.name) for h in Inventory(session).hosts()]
    assert hosts == [("docker_host", "standalone"), ("vm", "vm1")]


def test_quoted_secrets_are_masked():
    from app.masking import MASK, mask_text

    for text in ('--password="a b c"', "--password='a b c'", "--password=abc", 'TOKEN: "x"'):
        out = mask_text(text)
        assert MASK in out and "a b c" not in out and "abc" not in out and '"x"' not in out
    assert mask_text('KeyFile="/etc/x.pem"') == 'KeyFile="/etc/x.pem"'


def test_secret_edge_cases_are_masked():
    from app.masking import mask_text

    assert "CANARY" not in mask_text("--password=/CANARY")
    assert "CANARY" not in mask_text(r'--password="ab\"CANARY" --port 80')
    assert mask_text(r'--password="ab\"CANARY" --port 80').endswith(" --port 80")
    assert mask_text("--tls-key ./key.pem") == "--tls-key ./key.pem"


def test_runbook_api_and_markdown_mask_command_line_secrets(session):
    from app.core.analysis.inventory import Inventory
    from app.core.analysis.runbook import build_runbook
    from app.core.output.export.render import _runbook_md
    from app.models import Entity, EntitySnapshot, Relation, Scan

    scan = Scan(status="ok")
    session.add(scan)
    session.flush()
    unit = '[Service]\nExecStart=/opt/app --password=/CANARY1 --token="ab\\"CANARY2" --port 80\n'
    rows = [
        ("vm", "vm1", {}),
        (
            "service",
            "app",
            {
                "unit": {"name": "app.service"},
                "files": [{"path": "/etc/systemd/system/app.service", "content": unit}],
            },
        ),
    ]
    ents = {}
    for kind, name, attrs in rows:
        e = Entity(
            source="s",
            kind=kind,
            external_id=name,
            name=name,
            first_seen_scan=scan.id,
            last_seen_scan=scan.id,
        )
        session.add(e)
        session.flush()
        session.add(EntitySnapshot(scan_id=scan.id, entity_id=e.id, attributes=attrs, hash="x"))
        ents[kind] = e
    session.add(
        Relation(scan_id=scan.id, from_id=ents["service"].id, to_id=ents["vm"].id, type="runs_on")
    )
    session.commit()

    book = build_runbook(Inventory(session), ents["vm"], [])
    api_text = str(book)
    markdown = _runbook_md(book, None)
    for text in (api_text, markdown):
        assert "CANARY1" not in text and "CANARY2" not in text
        assert "--port 80" in text


def test_guest_runbook_has_recreate_command_and_tasks(client):
    # #56 feedback: VM and LXC runbooks need the Proxmox side, not only cores and RAM.
    vm = _book(client, "docker-01")
    assert vm["guest"]["command"].startswith("qm create 101")
    assert "--scsi1 tank:500,backup=0" in vm["guest"]["command"]
    assert vm["guest"]["backup_jobs"][0]["storage"] == "pbs"
    kinds = {t["kind"] for t in vm["tasks"]}
    assert "passthrough" in kinds and "proxmox_backup" not in kinds
    lxc = _book(client, "adguard")
    assert lxc["guest"]["command"].startswith("pct create 102 <storage>:vztmpl/<template>")
    assert {"lxc_template", "proxmox_backup"} <= {t["kind"] for t in lxc["tasks"]}
