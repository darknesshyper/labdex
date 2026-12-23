def test_demo_topology_and_notes(client):
    topo = client.get("/api/topology").json()
    assert len(topo["nodes"]) == 26
    assert len(topo["edges"]) == 26

    entity = next(n for n in topo["nodes"] if n["name"] == "vaultwarden")
    r = client.put(f"/api/entities/{entity['id']}/note", json={"markdown": "Backup: nightly"})
    assert r.status_code == 200

    client.post("/api/scans")  # a new scan must not touch notes
    detail = client.get(f"/api/entities/{entity['id']}").json()
    assert detail["note"] == "Backup: nightly"
    assert detail["attributes"]["image"]["reference"].startswith("vaultwarden/")


def test_entity_detail_lists_related_entities(client):
    topo = client.get("/api/topology").json()
    project = next(
        n for n in topo["nodes"] if n["kind"] == "compose_project" and n["name"] == "immich"
    )
    detail = client.get(f"/api/entities/{project['id']}").json()
    members = sorted(r["entity"]["name"] for r in detail["related"] if r["type"] == "member_of")
    assert members == ["immich-postgres", "immich-server"]
    assert "DB_PASSWORD: '********'" in detail["attributes"]["files"][0]["content"]


def test_container_detail_includes_its_compose_service(client):
    topo = client.get("/api/topology").json()
    server = next(n for n in topo["nodes"] if n["name"] == "immich-server")
    cs = client.get(f"/api/entities/{server['id']}").json()["compose_service"]
    assert cs["project"]["name"] == "immich"
    assert cs["blocks"][0]["yaml"].startswith("immich-server:\n")
    assert "immich-postgres" not in cs["blocks"][0]["yaml"].replace(
        "DB_HOSTNAME: immich-postgres", ""
    )

    traefik = next(n for n in topo["nodes"] if n["name"] == "traefik")
    assert (
        client.get(f"/api/entities/{traefik['id']}").json()["compose_service"]["reason"]
        == "not_mounted"
    )


def test_trigger_scan_returns_the_scan(client):
    # The UI shows "Scan {id} finished" from this response.
    body = client.post("/api/scans").json()
    assert isinstance(body.get("id"), int)
    assert body.get("status") in {"ok", "partial", "failed"}
