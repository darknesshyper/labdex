from app.collectors.linux import mask_unit_line
from app.core.analysis.diff import diff_attributes


def test_diff_follows_items_by_key_and_lists_added_removed():
    old = {
        "network": {"ports": ["0.0.0.0:80->80/tcp"]},
        "storage": {"binds": [{"source": "/srv/a", "target": "/data", "read_only": False}]},
        "files": [{"path": "/srv/x/compose.yaml", "content": "a: 1\nb: 2\n"}],
    }
    new = {
        "network": {"ports": ["0.0.0.0:80->80/tcp", "0.0.0.0:443->443/tcp"]},
        "storage": {"binds": [{"source": "/srv/b", "target": "/data", "read_only": False}]},
        "files": [{"path": "/srv/x/compose.yaml", "content": "a: 1\nb: 3\n"}],
    }
    d = diff_attributes(old, new)
    assert d["network.ports"]["added"] == ["0.0.0.0:443->443/tcp"]
    assert d["network.ports"]["removed"] == []
    assert d["storage.binds[/data].source"] == {"old": "/srv/a", "new": "/srv/b"}
    lines = d["files[/srv/x/compose.yaml].content"]["lines"]
    assert "-b: 2" in lines and "+b: 3" in lines


def test_diff_item_added_or_removed():
    d = diff_attributes(
        {"files": [{"path": "/a", "content": "x"}]},
        {"files": [{"path": "/a", "content": "x"}, {"path": "/b", "content": "y"}]},
    )
    assert d == {"files[/b]": {"old": None, "new": {"path": "/b", "content": "y"}}}


def test_unit_file_diff_is_by_line_and_stays_masked():
    old, new = (
        {"files": [{"path": "/etc/systemd/system/app.service", "content": text}]}
        for text in (
            "[Service]\n" + mask_unit_line("Environment=API_TOKEN=made-up-1") + "\nUser=app\n",
            "[Service]\n" + mask_unit_line("Environment=API_TOKEN=made-up-2") + "\nUser=root\n",
        )
    )
    d = diff_attributes(old, new)
    assert "made-up" not in str(d)
    lines = d["files[/etc/systemd/system/app.service].content"]["lines"]
    assert [x for x in lines if x[0] in "+-"] == ["-User=app", "+User=root"]


def test_scans_list_counts_changes(client):
    scans = client.get("/api/scans").json()
    assert scans[0]["changes"] > 0  # the first demo scan adds everything


def test_scans_list_includes_an_older_scan(client):
    first = client.get("/api/scans").json()[0]["id"]
    client.post("/api/scans")
    client.post("/api/scans")
    ids = [s["id"] for s in client.get("/api/scans", params={"limit": 1}).json()]
    assert first not in ids
    ids = [s["id"] for s in client.get("/api/scans", params={"limit": 1, "include": first}).json()]
    assert ids[-1] == first and len(ids) == 2
    assert len(client.get("/api/scans", params={"limit": 1, "include": 9999}).json()) == 1


def test_schedule_can_be_changed(client):
    assert client.get("/api/schedule").json() == {"interval_hours": 0, "next_run": None}
    r = client.put("/api/schedule", json={"interval_hours": 6})
    assert r.json()["interval_hours"] == 6
    assert r.json()["next_run"] is not None
    assert client.put("/api/schedule", json={"interval_hours": -1}).status_code == 422
    assert client.put("/api/schedule", json={"interval_hours": 0}).json()["next_run"] is None
