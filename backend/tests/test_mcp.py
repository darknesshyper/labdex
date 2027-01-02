"""#233: read-only MCP server for AI assistants."""

import base64
import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, select

from app import db
from app.api import mcp_routes
from app.config import settings
from app.core.output.export.render import runbook_md
from app.core.scan.run import run_scan
from app.main import app
from app.models import Change, Entity, EntitySnapshot, Note
from tests.test_runbook_keep import _broken, _source

TOKEN = "made-up-token-for-the-tests-0123456789"
MODERN = "2026-07-28"
LEGACY = "2025-11-25"
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientCapabilities": {},
}
TOOLS = ["search", "get_entry", "get_dependencies", "list_runbooks", "get_runbook", "list_changes"]


@pytest.fixture
def mcp(client, monkeypatch):
    """The demo homelab, with MCP on and one API token. Sends no CSRF header."""
    monkeypatch.setattr(settings, "mcp", True)
    monkeypatch.setattr(settings, "api_token", TOKEN)
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


def call(http, method, params=None, *, headers=None, meta=META, id_=1):
    """A request as a client of the current protocol version sends it."""
    params = {**(params or {}), **({"_meta": meta} if meta is not None else {})}
    sent = {"MCP-Protocol-Version": MODERN, "Mcp-Method": method}
    if "name" in params:
        sent["Mcp-Name"] = params["name"]
    sent |= headers or {}
    body = {"jsonrpc": "2.0", "id": id_, "method": method, "params": params}
    return http.post("/mcp", json=body, headers={k: v for k, v in sent.items() if v is not None})


def legacy(http, method, params=None, *, version=LEGACY, id_=1):
    """The same as an older client sends it."""
    body = {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}
    return http.post(
        "/mcp", json=body, headers={"MCP-Protocol-Version": version} if version else {}
    )


def tool(http, name, **arguments):
    """What a tool answers: (text, is_error)."""
    r = call(http, "tools/call", {"name": name, "arguments": arguments})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    (content,) = result["content"]
    assert content["type"] == "text"
    return content["text"], result["isError"]


def data(http, name, **arguments):
    text, is_error = tool(http, name, **arguments)
    assert not is_error, text
    return json.loads(text)


def entry_id(http, name, kind):
    hits = data(http, "search", query=name)["hits"]
    return next(
        h["entity"]["id"]
        for h in hits
        if (h["entity"]["name"], h["entity"]["kind"]) == (name, kind)
    )


# --- access --------------------------------------------------------------------------------------


def test_off_by_default(client):
    for method in ("POST", "GET", "DELETE"):
        assert client.request(method, "/mcp").status_code == 404


@pytest.mark.parametrize("auth", ["none", "password", "proxy"])
@pytest.mark.parametrize("header", [None, "Bearer wrong", f"Basic {TOKEN}"])
def test_needs_an_api_token_in_every_login_mode(mcp, monkeypatch, auth, header):
    monkeypatch.setattr(settings, "auth", auth)
    r = call(TestClient(app), "tools/list", headers={"Authorization": header, "Remote-User": "me"})
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"
    assert call(mcp, "tools/list").status_code == 200


def test_other_web_pages_are_refused(mcp):
    assert call(mcp, "tools/list", headers={"Origin": "https://evil.example"}).status_code == 403
    assert call(mcp, "tools/list", headers={"Origin": "null"}).status_code == 403
    assert call(mcp, "tools/list", headers={"Origin": "http://["}).status_code == 403
    assert call(mcp, "tools/list", headers={"Origin": "http://testserver"}).status_code == 200


def test_the_host_name_is_checked(mcp, monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", "labdex.home.lan")
    assert call(mcp, "tools/list").status_code == 400


def test_the_token_still_cannot_write_to_the_api(mcp, monkeypatch):
    monkeypatch.setattr(settings, "auth", "password")
    r = mcp.post("/api/scans", headers={"X-Labdex-CSRF": "1"})
    assert r.status_code == 403


# --- protocol -------------------------------------------------------------------------------------


def test_discover(mcp):
    result = call(mcp, "server/discover").json()["result"]
    assert MODERN in result["supportedVersions"]
    assert result["capabilities"] == {"tools": {}}
    assert result["resultType"] == "complete"
    assert result["cacheScope"] == "private"
    assert result["ttlMs"] > 0
    assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "labdex"


def test_every_tool_says_that_it_only_reads(mcp):
    result = call(mcp, "tools/list").json()["result"]
    assert [t["name"] for t in result["tools"]] == TOOLS
    assert result["resultType"] == "complete"
    assert {"ttlMs", "cacheScope"} <= set(result)
    for t in result["tools"]:
        assert t["annotations"] == {"readOnlyHint": True, "openWorldHint": False}
        assert t["inputSchema"]["type"] == "object"
        assert t["inputSchema"]["additionalProperties"] is False
        assert t["description"]


def test_an_older_client_starts_with_initialize(mcp):
    params = {"protocolVersion": LEGACY, "capabilities": {}, "clientInfo": {"name": "c"}}
    r = legacy(mcp, "initialize", params, version=None)
    result = r.json()["result"]
    assert result["protocolVersion"] == LEGACY
    assert result["serverInfo"]["name"] == "labdex"
    assert result["capabilities"] == {"tools": {}}
    assert "mcp-session-id" not in r.headers
    started = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    r = mcp.post("/mcp", json=started, headers={"MCP-Protocol-Version": LEGACY})
    assert (r.status_code, r.content) == (202, b"")
    assert legacy(mcp, "ping").json()["result"] == {}
    assert len(legacy(mcp, "tools/list").json()["result"]["tools"]) == len(TOOLS)
    found = legacy(mcp, "tools/call", {"name": "search", "arguments": {"query": "immich"}})
    assert "immich-server" in found.json()["result"]["content"][0]["text"]


@pytest.mark.parametrize(
    ("asked", "answered"), [("2025-06-18", "2025-06-18"), ("2024-11-05", LEGACY), (None, LEGACY)]
)
def test_initialize_settles_on_a_version_both_know(mcp, asked, answered):
    params = {"protocolVersion": asked} if asked else {}
    result = legacy(mcp, "initialize", params, version=None).json()["result"]
    assert result["protocolVersion"] == answered


def test_an_unknown_version_gets_the_supported_ones(mcp):
    version = "2099-01-01"
    meta = {**META, "io.modelcontextprotocol/protocolVersion": version}
    r = call(mcp, "tools/list", meta=meta, headers={"MCP-Protocol-Version": version})
    assert r.status_code == 400
    error = r.json()["error"]
    assert error["code"] == -32022
    assert error["data"]["requested"] == version
    assert MODERN in error["data"]["supported"]


@pytest.mark.parametrize(
    "headers",
    [
        {"MCP-Protocol-Version": None},
        {"MCP-Protocol-Version": LEGACY},
        {"Mcp-Method": None},
        {"Mcp-Method": "tools/list"},
        {"Mcp-Name": None},
        {"Mcp-Name": "get_entry"},
        {"Mcp-Name": "=?base64?%%%?="},
    ],
)
def test_headers_must_match_the_body(mcp, headers):
    r = call(mcp, "tools/call", {"name": "list_runbooks"}, headers=headers)
    assert (r.status_code, r.json()["error"]["code"]) == (400, -32020)


def test_an_encoded_name_header_is_understood(mcp):
    name = base64.b64encode(b"list_runbooks").decode()
    r = call(
        mcp, "tools/call", {"name": "list_runbooks"}, headers={"Mcp-Name": f"=?base64?{name}?="}
    )
    assert r.json()["result"]["isError"] is False


def test_missing_client_capabilities(mcp):
    meta = {"io.modelcontextprotocol/protocolVersion": MODERN}
    r = call(mcp, "tools/list", meta=meta)
    assert (r.status_code, r.json()["error"]["code"]) == (400, -32602)


@pytest.mark.parametrize("method", ["resources/list", "scans/start", "subscriptions/listen"])
def test_unknown_methods(mcp, method):
    r = call(mcp, method)
    assert (r.status_code, r.json()["error"]["code"]) == (404, -32601)
    r = legacy(mcp, method)
    assert (r.status_code, r.json()["error"]["code"]) == (200, -32601)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("{not json", -32700),
        ("\xff", -32700),
        ("[" * 5000, -32700),
        ("[]", -32600),
        ('"text"', -32600),
        ('{"jsonrpc": "2.0", "id": 1}', -32600),
        ('{"id": 1, "method": "ping"}', -32600),
        ('{"jsonrpc": "2.0", "id": {}, "method": "ping"}', -32600),
        ('{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []}', -32600),
    ],
)
def test_malformed_messages(mcp, body, code):
    r = mcp.post("/mcp", content=body.encode("latin-1"))
    assert (r.status_code, r.json()["error"]["code"]) == (400, code)


def test_there_is_no_stream_to_open(mcp):
    for method in ("GET", "DELETE"):
        r = mcp.request(method, "/mcp")
        assert (r.status_code, r.headers["allow"]) == (405, "POST")


def test_unknown_tool(mcp):
    r = call(mcp, "tools/call", {"name": "start_scan", "arguments": {}})
    assert r.json()["error"]["code"] == -32602


@pytest.mark.parametrize(
    ("name", "arguments", "says"),
    [
        ("search", {}, "query"),
        ("search", {"query": "x", "limit": 0}, "limit"),
        ("search", {"query": "x", "scan": True}, "scan"),
        ("get_entry", {"id": "abc"}, "id"),
        ("get_entry", {"id": 2**70}, "id"),
        ("get_entry", {"id": 99999}, "not found"),
        ("get_dependencies", {"id": 99999}, "not found"),
        ("get_runbook", {"id": 99999}, "not found"),
        ("list_changes", {"days": -1}, "days"),
    ],
)
def test_wrong_arguments_are_explained_to_the_assistant(mcp, name, arguments, says):
    text, is_error = tool(mcp, name, **arguments)
    assert is_error
    assert says in text


def test_an_unexpected_error_shows_no_details(mcp, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(mcp_routes, "search", broken)
    r = call(mcp, "tools/call", {"name": "search", "arguments": {"query": "x"}})
    assert r.json()["error"]["code"] == -32603
    assert "secret detail" not in r.text


# --- tools ----------------------------------------------------------------------------------------


def test_find_a_service_and_read_its_runbook(mcp):
    immich = entry_id(mcp, "immich-server", "container")
    text, is_error = tool(mcp, "get_runbook", id=immich)
    assert not is_error
    assert text.startswith("# Rebuild docker-01\n")  # the VM it runs on
    assert "immich-server" in text


def test_search_says_how_old_the_answer_is(mcp):
    answer = data(mcp, "search", query="immich", limit=1)
    assert len(answer["hits"]) == 1
    assert answer["last_scan"]["status"] == "ok"
    assert answer["last_scan"]["finished_at"]


def test_an_entry_is_what_the_api_returns(mcp, client):
    immich = entry_id(mcp, "immich-server", "container")
    from_api = client.get(f"/api/entities/{immich}").json()
    entry = data(mcp, "get_entry", id=immich)
    assert entry.items() <= from_api.items()
    assert set(from_api) - set(entry) == {"impact"}  # see get_dependencies


def test_which_vm_runs_immich(mcp):
    answer = data(mcp, "get_dependencies", id=entry_id(mcp, "immich-server", "container"))
    assert answer["entity"]["name"] == "immich-server"
    needs = {(n["entity"]["kind"], n["entity"]["name"]) for n in answer["needs"]}
    assert {("vm", "docker-01"), ("node", "pve1"), ("container", "immich-postgres")} <= needs
    affected = {(n["entity"]["kind"], n["entity"]["name"]) for n in answer["needed_by"]}
    assert ("domain", "photos.home.example") in affected
    assert ("vm", "docker-01") not in affected


def test_runbooks_of_all_hosts(mcp, client):
    assert data(mcp, "list_runbooks") == client.get("/api/runbooks").json()


def test_an_entry_without_a_host_has_no_runbook(mcp):
    text, is_error = tool(mcp, "get_runbook", id=entry_id(mcp, "docker-01.lan", "dns_record"))
    assert is_error
    assert "No runbook" in text


def test_changes_of_the_last_days(mcp, client, session):
    for snapshot in session.exec(
        select(EntitySnapshot).join(Entity).where(Entity.name == "vaultwarden")
    ):
        snapshot.attributes = {"old": True}
        snapshot.hash = "other"
        session.add(snapshot)
    session.commit()
    assert client.post("/api/scans").status_code == 200
    answer = data(mcp, "list_changes", days=1, limit=2)
    assert [c["kind"] for c in answer["changes"]] == ["modified", "modified"]  # newest first
    assert {c["entity"]["name"] for c in answer["changes"]} == {"vaultwarden"}
    assert answer["changes"][0]["scan_id"] == 2
    assert answer["more"] > 0


def _rows(engine):
    with Session(engine) as session:
        return {
            table.name: sorted(map(repr, session.execute(table.select()).all()))
            for table in SQLModel.metadata.sorted_tables
        }


def test_no_tool_changes_anything(mcp, engine):
    with Session(engine) as session:
        session.add(Note(entity_id=1, markdown="my note"))
        session.commit()
    before = _rows(engine)
    docker = entry_id(mcp, "docker-01", "vm")
    for name in TOOLS:
        arguments = {"query": "docker"} if name == "search" else {"id": docker}
        if name.startswith("list_"):
            arguments = {}
        assert tool(mcp, name, **arguments)[1] is False
    assert _rows(engine) == before


def test_before_the_first_scan(mcp, engine, monkeypatch):
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    assert data(mcp, "search", query="immich") == {"last_scan": None, "hits": []}
    assert data(mcp, "list_runbooks") == []
    assert data(mcp, "list_changes") == {"changes": [], "more": 0}


def test_secrets_stay_masked(mcp, session):
    """An entry of an older version, stored before it was masked, is masked by the search."""
    row = session.exec(
        select(EntitySnapshot).join(Entity).where(Entity.name == "vaultwarden")
    ).first()
    row.attributes = {"config": {"env": {"ADMIN_TOKEN": "s3cret-value"}}}
    session.add(row)
    session.commit()
    text, _ = tool(mcp, "search", query="admin_token")
    assert "vaultwarden" in text
    assert "s3cret-value" not in text


RAW = "made-up-value-7"


def _stored_before(session, name, attributes, diff=None):
    """What an older version stored about an entry of the demo, with its weaker masking."""
    row = session.exec(select(EntitySnapshot).join(Entity).where(Entity.name == name)).first()
    row.attributes = attributes
    session.add(row)
    if diff is not None:
        change = session.exec(select(Change).where(Change.entity_id == row.entity_id)).first()
        change.kind, change.diff = "modified", diff
        session.add(change)
    session.commit()
    return row.entity_id


def test_an_entry_from_before_a_masking_rule_is_masked_again(mcp, session):
    id_ = _stored_before(
        session,
        "vaultwarden",
        {
            "env": {"DB_PW": RAW, "key": RAW, "TZ": "Europe/Berlin", "HOOK": f"Bearer {RAW}"},
            "labels": {"app.token.main": RAW},
            "command": ["serve", "--api-key", RAW],
            "ports": [{"port": 8080}],
        },
    )
    text, _ = tool(mcp, "get_entry", id=id_)
    assert RAW not in text
    attributes = json.loads(text)["attributes"]
    assert attributes["env"]["DB_PW"] == "********"
    assert attributes["env"]["TZ"] == "Europe/Berlin"
    assert attributes["command"][:2] == ["serve", "--api-key"]
    assert attributes["ports"] == [{"port": 8080}]


def test_changes_from_before_a_masking_rule_are_masked_again(mcp, session):
    """The first scan after an update compares a value as it was with the masked one."""
    compose = f"services:\n  app:\n    command:\n    - serve\n    - --api-key\n    - {RAW}\n"
    masked = compose.replace(RAW, "'********'")
    diff = {
        "env.DB_PW": {"old": RAW, "new": "********"},
        "env.key": {"old": RAW, "new": None},
        "labels.app.token.main": {"old": RAW, "new": None},
        "image.tag": {"old": "1.0", "new": "1.1"},
        "command": {
            "old": ["--api-key", RAW],
            "new": ["--api-key", "********"],
            "added": ["********"],
            "removed": [RAW],
        },
        "files[/srv/app/compose.yaml].content": {
            "old": compose,
            "new": masked,
            "lines": [f"-    - {RAW}", "+    - '********'"],
        },
        "files[/srv/app/old.yaml]": {
            "old": {"path": "/srv/app/old.yaml", "content": compose, "error": None},
            "new": None,
        },
    }
    id_ = _stored_before(session, "vaultwarden", {}, diff)
    for name, arguments in (("get_entry", {"id": id_}), ("list_changes", {"limit": 500})):
        text, _ = tool(mcp, name, **arguments)
        assert RAW not in text
        changes = json.loads(text)["changes"]
        answer = next(c["diff"] for c in changes if "env.DB_PW" in (c["diff"] or {}))
        assert answer.keys() == diff.keys()
        assert answer["image.tag"] == {"old": "1.0", "new": "1.1"}
        assert answer["command"]["new"] == ["--api-key", "********"]


def test_a_compose_block_from_before_a_masking_rule_is_masked_again(mcp, session):
    immich = entry_id(mcp, "immich-server", "container")
    project = data(mcp, "get_entry", id=immich)["compose_service"]["project"]
    content = (
        "services:\n  immich-server:\n    image: immich:1\n    command:\n"
        f"    - --api-key\n    - {RAW}\n"
    )
    _stored_before(
        session, project["name"], {"files": [{"path": "/srv/compose.yaml", "content": content}]}
    )
    (block,) = data(mcp, "get_entry", id=immich)["compose_service"]["blocks"]
    assert "image: immich:1" in block["yaml"]
    assert "--api-key" in block["yaml"] and RAW not in block["yaml"]
    text, _ = tool(mcp, "get_runbook", id=immich)
    assert "--api-key" in text and RAW not in text


def test_masking_again_leaves_the_demo_as_it_is(mcp, client, session):
    """Whatever was stored with the rules of today comes out unchanged."""
    for id_ in session.exec(select(Entity.id)).all():
        from_api = client.get(f"/api/entities/{id_}").json()
        from_api.pop("impact")
        assert data(mcp, "get_entry", id=id_) == from_api
        if (book := client.get(f"/api/runbooks/{id_}")).status_code == 200:
            assert tool(mcp, "get_runbook", id=id_) == (runbook_md(book.json(), None), False)


def test_a_service_of_an_unreachable_host_leads_to_its_kept_runbook(mcp, tmp_path):
    a = _source(tmp_path, "dockera", ["app-a"])
    b = _source(tmp_path, "dockerb", ["app-b"])
    with Session(db.get_engine()) as session:
        run_scan(session, [a, b])
        service = entry_id(mcp, "app-b", "container")
        run_scan(session, [a, _broken("dockerb")])
    text, is_error = tool(mcp, "get_runbook", id=service)
    assert not is_error and text.startswith("# Rebuild dockerb\n")

    with Session(db.get_engine()) as session:
        run_scan(session, [a])  # taken out of the config: now it is really gone
    assert tool(mcp, "get_runbook", id=service)[1]
