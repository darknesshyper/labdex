"""Request limits (security review, V1, V3, V4)."""


def test_schedule_needs_at_least_five_minutes(client):
    assert client.put("/api/schedule", json={"interval_hours": 0.0001}).status_code == 422
    assert client.put("/api/schedule", json={"interval_hours": 0}).status_code == 200
    assert client.put("/api/schedule", json={"interval_hours": 0.5}).status_code == 200


def test_scan_list_limit_is_bounded(client):
    assert client.get("/api/scans?limit=-1").status_code == 422
    assert client.get("/api/scans?limit=501").status_code == 422
    assert client.get("/api/scans?limit=5").status_code == 200


def test_huge_ids_are_rejected_not_a_server_error(client):
    huge = 2**70
    for path in (
        f"/api/entities/{huge}",
        f"/api/runbooks/{huge}",
        f"/api/changes?scan_id={huge}",
        f"/api/scans?include={huge}",
    ):
        assert client.get(path).status_code == 422, path
    assert client.get("/api/entities/0").status_code == 422


def test_notes_and_tasks_have_a_length_limit(client):
    entity = client.get("/api/entities").json()[0]["id"]
    big = "x" * 100_001
    assert client.put(f"/api/entities/{entity}/note", json={"markdown": big}).status_code == 422
    host = client.get("/api/runbooks").json()[0]["id"]
    r = client.put(f"/api/runbooks/{host}/tasks", json={"text": "y" * 2001, "done": False})
    assert r.status_code == 422
