"""#87: what depends on an entity."""

from app.core.analysis.impact import dependents


def test_walks_backwards_through_relations():
    # 1 node <- 2 vm <- 3 container <- 4 domain ; 5 dns -> 2 ; 3 member_of 6 project ; 7 -> 3 depends_on
    rels = [
        (2, 1, "runs_on"),
        (3, 2, "runs_on"),
        (4, 3, "routes_to"),
        (5, 2, "resolves_to"),
        (3, 6, "member_of"),
        (7, 3, "depends_on"),
    ]
    found = {d["id"]: d for d in dependents(rels, 1)}
    assert set(found) == {2, 3, 4, 5, 6, 7}
    assert found[2]["depth"] == 1 and found[2]["via"] == "runs_on"
    assert found[4]["through"] == 3 and found[4]["depth"] == 3
    assert found[6]["via"] == "member_of"


def test_leaf_and_cycles():
    assert dependents([(2, 1, "runs_on")], 2) == []
    rels = [(1, 2, "depends_on"), (2, 1, "depends_on")]
    assert [d["id"] for d in dependents(rels, 1)] == [2]


def test_tree_order():
    rels = [(2, 1, "runs_on"), (3, 1, "runs_on"), (4, 2, "runs_on")]
    assert [d["id"] for d in dependents(rels, 1)] == [2, 4, 3]


def test_entity_detail_and_runbook_list_dependents(client):
    client.post("/api/scans", headers={"X-Labdex-CSRF": "1"})
    host_id = client.get("/api/runbooks").json()[0]["id"]
    host = {"id": host_id}
    impact = client.get(f"/api/entities/{host['id']}").json()["impact"]
    assert impact and all(d["entity"]["name"] for d in impact)
    book = client.get(f"/api/runbooks/{host['id']}").json()
    assert {d["id"] for d in book["impact"]} == {d["id"] for d in impact}


def test_entity_detail_says_whether_there_is_a_runbook(client):
    client.post("/api/scans")
    hosts = {b["id"] for b in client.get("/api/runbooks").json()}
    ids = [e["id"] for e in client.get("/api/entities").json()]
    assert hosts and hosts == {
        i for i in ids if client.get(f"/api/entities/{i}").json()["has_runbook"]
    }
