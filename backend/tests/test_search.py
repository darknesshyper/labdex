"""Search across the latest scan (#64)."""


def _search(client, q):
    r = client.get("/api/search", params={"q": q})
    assert r.status_code == 200
    return r.json()


def test_name_match_ranks_first(client):
    hits = _search(client, "adguard")
    assert hits and hits[0]["entity"]["name"] == "adguard"


def test_finds_attribute_values_with_field_and_snippet(client):
    hits = _search(client, "immich")
    assert hits
    field_hits = [m for h in hits for m in h["matches"]]
    assert any("immich" in m["text"].lower() for m in field_hits)
    assert all(m["field"] for m in field_hits)


def test_all_words_must_match(client):
    assert _search(client, "adguard zzz-not-there") == []
    assert _search(client, "   ") == []


def test_notes_are_searchable(client):
    eid = _search(client, "adguard")[0]["entity"]["id"]
    assert client.put(
        f"/api/entities/{eid}/note", json={"markdown": "Qwertzuiop stick on port 2"}
    ).status_code in (200, 204)
    hits = _search(client, "qwertzuiop")
    assert [h["entity"]["id"] for h in hits] == [eid]
    assert hits[0]["matches"][0]["field"] == "note"


def test_masked_secrets_are_not_found(client):
    # DB_PASSWORD of immich-server is stored masked: the key is findable, the value is not.
    hits = _search(client, "db_password")
    assert hits and all("********" in m["text"] for h in hits for m in h["matches"])


def test_env_var_name_finds_container_even_when_value_masked(client):
    hits = _search(client, "db_hostname")
    assert any(h["entity"]["name"] == "immich-server" for h in hits)
    m = next(m for h in hits for m in h["matches"] if m["field"].endswith("DB_HOSTNAME"))
    assert m["text"] == "immich-postgres"


def test_unmasked_legacy_snapshot_is_masked_in_results(client, session):
    from sqlmodel import select

    from app.models import EntitySnapshot

    client.post("/api/scans")
    snap = session.exec(select(EntitySnapshot).order_by(EntitySnapshot.scan_id.desc())).first()
    snap.attributes = {
        **(snap.attributes or {}),
        "legacy": {"env": {"OLD_PASSWORD": "hunter2plain"}, "cmd": "app --token=zz9secretzz"},
    }
    session.add(snap)
    session.commit()
    assert _search(client, "hunter2plain") == []
    assert _search(client, "zz9secretzz") == []
    hits = _search(client, "OLD_PASSWORD")
    assert hits and "hunter2plain" not in str(hits)


def test_the_mask_itself_can_be_searched(client):
    assert any("********" in m["text"] for h in _search(client, "****") for m in h["matches"])
