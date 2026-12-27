"""Tags on entries, set by hand or by the container label labdex.tags (#100)."""

from sqlmodel import select

from app.core.analysis.tags import parse_tags
from app.core.output.export import build_export
from app.models import EntityTag


def _entities(client):
    return {(e["kind"], e["name"]): e for e in client.get("/api/entities").json()}


def _set(client, entity, tags):
    return client.put(f"/api/entities/{entity['id']}/tags", json={"tags": tags})


def test_tags_are_cleaned_and_sorted():
    assert parse_tags([" Media,  home   lab,,", "media", "B"]) == ["b", "home lab", "media"]


def test_tag_set_by_hand_survives_a_scan(client):
    pve = _entities(client)["node", "pve1"]
    assert pve["tags"] == []
    assert _set(client, pve, ["Production", "production", "rack, basement"]).json() == [
        "basement",
        "production",
        "rack",
    ]
    assert client.post("/api/scans").status_code == 200

    assert _entities(client)["node", "pve1"]["tags"] == ["basement", "production", "rack"]
    detail = client.get(f"/api/entities/{pve['id']}").json()
    assert detail["tags"] == ["basement", "production", "rack"]
    assert detail["label_tags"] == []

    assert _set(client, pve, []).json() == []
    assert _entities(client)["node", "pve1"]["tags"] == []


def test_label_tags_join_the_ones_set_by_hand(client):
    immich = _entities(client)["container", "immich-server"]
    assert immich["tags"] == ["family", "media"]  # from the label
    _set(client, immich, ["media", "production"])

    detail = client.get(f"/api/entities/{immich['id']}").json()
    assert detail["tags"] == ["media", "production"]
    assert detail["label_tags"] == ["family", "media"]
    merged = ["family", "media", "production"]
    assert _entities(client)["container", "immich-server"]["tags"] == merged
    nodes = {n["id"]: n for n in client.get("/api/topology").json()["nodes"]}
    assert nodes[immich["id"]]["tags"] == merged
    assert client.get("/api/network").json()["tags"][str(immich["id"])] == merged


def test_tags_are_checked(client):
    pve = _entities(client)["node", "pve1"]
    assert _set(client, pve, ["x" * 51]).status_code == 422
    assert _set(client, pve, ["x"] * 21).status_code == 422
    assert client.put("/api/entities/999999/tags", json={"tags": ["x"]}).status_code == 404


def test_tags_are_exported_and_searchable(client, session):
    pve = _entities(client)["node", "pve1"]
    _set(client, pve, ["basement"])
    pages = build_export(session)
    assert "**Tags:** `basement`" in pages["node/pve1.md"]
    assert "**Tags:** `family`, `media`" in pages["container/immich-server.md"]
    assert "**Tags:**" not in pages["container/traefik.md"]

    hits = client.get("/api/search", params={"q": "basement"}).json()
    assert [(h["entity"]["id"], h["matches"]) for h in hits] == [
        (pve["id"], [{"field": "tags", "text": "basement"}])
    ]


def test_a_device_entered_by_hand_can_be_tagged(client, session):
    ups = client.post("/api/devices", json={"name": "ups-1", "device_type": "ups"}).json()
    assert _set(client, ups, ["Basement"]).json() == ["basement"]
    assert client.post("/api/scans").status_code == 200
    assert _entities(client)["device", "ups-1"]["tags"] == ["basement"]
    hits = client.get("/api/search", params={"q": "basement"}).json()
    assert [h["entity"]["id"] for h in hits] == [ups["id"]]

    assert client.delete(f"/api/devices/{ups['id']}").status_code < 300
    assert session.exec(select(EntityTag)).all() == []
    assert _set(client, ups, ["basement"]).status_code == 404
    assert session.exec(select(EntityTag)).all() == []
