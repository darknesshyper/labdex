def test_demo_topology_and_notes(client):
    topo = client.get("/api/topology").json()
    assert len(topo["nodes"]) == 11
    assert len(topo["edges"]) == 11

    entity = next(n for n in topo["nodes"] if n["name"] == "vaultwarden")
    r = client.put(f"/api/entities/{entity['id']}/note", json={"markdown": "Backup: nightly"})
    assert r.status_code == 200

    client.post("/api/scans")  # a new scan must not touch notes
    detail = client.get(f"/api/entities/{entity['id']}").json()
    assert detail["note"] == "Backup: nightly"
    assert detail["attributes"]["image"]["reference"].startswith("vaultwarden/")
