from app.collectors.base import CollectedEntity
from app.collectors.dns import adguard_result, pihole_result
from app.core.scan.names import resolve_names


def by_name(result):
    return {e.name: e for e in result.entities}


def test_adguard_rewrites_and_leases():
    result = by_name(
        adguard_result(
            [
                {"domain": "NAS.lan.", "answer": "10.0.10.30"},
                {"domain": "nas.lan", "answer": "fd00::30"},
                {"domain": "photos.lan", "answer": "nas.lan"},
                {"domain": "", "answer": "1.2.3.4"},
            ],
            {
                "enabled": True,
                "leases": [
                    {"mac": "AA:BB:CC:00:00:01", "ip": "10.0.10.50", "hostname": "phone"},
                    {"mac": "aa:bb:cc:00:00:02", "ip": "10.0.10.30", "hostname": "nas"},
                ],
                "static_leases": [
                    {"mac": "aa:bb:cc:00:00:02", "ip": "10.0.10.30", "hostname": "nas"}
                ],
            },
        )
    )
    nas = result["nas.lan"].attributes["dns"]
    assert nas["answers"] == ["10.0.10.30", "fd00::30"] and nas["types"] == ["A", "AAAA"]
    assert result["photos.lan"].attributes["dns"]["types"] == ["CNAME"]
    assert result["phone"].external_id == "aa:bb:cc:00:00:01"
    assert result["nas"].attributes["dhcp"]["static"] is True
    assert len(result) == 4


def test_adguard_without_dhcp():
    assert [
        e.kind for e in adguard_result([], {"enabled": False, "leases": [{"ip": "x"}]}).entities
    ] == []
    assert adguard_result([], None).entities == []


def test_pihole_hosts_cnames_and_leases():
    result = by_name(
        pihole_result(
            ["10.0.10.30 nas.lan nas", "bad"],
            ["photos.lan,nas.lan,300", "broken"],
            [
                {
                    "ip": "10.0.10.50",
                    "hwaddr": "aa:bb:cc:00:00:01",
                    "name": "phone",
                    "expires": 1767000000,
                },
                {"ip": "10.0.10.60", "hwaddr": "aa:bb:cc:00:00:03", "name": "*", "expires": 0},
            ],
        )
    )
    assert set(result) == {"nas.lan", "nas", "photos.lan", "phone", "10.0.10.60"}
    assert result["photos.lan"].attributes["dns"]["answers"] == ["nas.lan"]
    assert result["10.0.10.60"].attributes["dhcp"]["static"] is True
    assert result["phone"].attributes["dhcp"]["static"] is False


def test_names_link_to_machines():
    def ent(kind, eid, **attrs):
        return ("s", CollectedEntity(kind=kind, external_id=eid, name=eid, attributes=attrs))

    entities = [
        ent("vm", "101", ips=["10.0.10.21"]),
        ent("docker_host", "docker-01", address="10.0.10.21"),
        ent("linux_host", "nas", address="10.0.10.30"),
        ent("vm", "a", ips=["10.0.10.99"]),
        ent("vm", "b", ips=["10.0.10.99"]),
        ent("linux_host", "host-99", address="10.0.10.99"),  # must not win over the ambiguous VMs
        ent("dns_record", "docker.lan", dns={"answers": ["10.0.10.21"]}),
        ent("dns_record", "nas.lan", dns={"answers": ["10.0.10.30"]}),
        ent("dns_record", "alias.lan", dns={"answers": ["nas.lan"]}),
        ent("dns_record", "dup.lan", dns={"answers": ["10.0.10.99"]}),
        ent("dhcp_lease", "aa", dhcp={"ip": "10.0.10.30"}),
        ent("dhcp_lease", "bb", dhcp={"ip": "10.0.10.77"}),
    ]
    links = {(f[2], t[2]) for f, t, rel in resolve_names(entities) if rel == "resolves_to"}
    assert links == {
        ("docker.lan", "101"),  # the VM wins over the Docker host on it
        ("nas.lan", "nas"),
        ("alias.lan", "nas.lan"),
        ("aa", "nas"),
    }


class FakeResponse:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(str(self.status_code))

    def json(self):
        return self.data


def test_pihole_collector_logs_in_and_out(monkeypatch):
    import requests

    from app.collectors.dns import PiholeCollector
    from app.config import SourceConfig

    calls = []

    def post(self, url, json=None, timeout=None):
        calls.append(("POST", url, json))
        return FakeResponse({"session": {"valid": True, "sid": "abc"}})

    def get(self, url, timeout=None):
        calls.append(("GET", url, self.headers.get("X-FTL-SID")))
        if url.endswith("/hosts"):
            return FakeResponse({"config": {"dns": {"hosts": ["10.0.0.5 nas.lan"]}}})
        if url.endswith("/cnameRecords"):
            return FakeResponse({"config": {"dns": {"cnameRecords": []}}})
        return FakeResponse({}, 404)  # DHCP disabled

    def delete(self, url, timeout=None):
        calls.append(("DELETE", url, self.headers.get("X-FTL-SID")))
        return FakeResponse({})

    monkeypatch.setattr(requests.Session, "post", post)
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(requests.Session, "delete", delete)
    source = SourceConfig(name="ph", type="pihole", options={"url": "http://ph/", "password": "pw"})
    result = PiholeCollector().collect(source)
    assert [e.name for e in result.entities] == ["nas.lan", "ph"]
    assert result.entities[1].attributes["unreadable"] == ["filters", "dns_settings"]
    assert calls[0] == ("POST", "http://ph/api/auth", {"password": "pw"})
    assert all(c[2] == "abc" for c in calls[1:])
    assert calls[-1][0] == "DELETE"


# -- the server itself: lists, rules, settings (#112) ---------------------------------------
STATUS = {
    "enabled": True,
    "filters": [
        {
            "id": 1,
            "name": "Main https://user:hunter2@lists.example.com/a.txt",
            "url": "https://lists.example.com/a.txt?token=hunter2",
            "enabled": True,
            "rules_count": 100,
            "last_updated": "2026-12-01T04:00:00Z",
        }
    ],
    "whitelist_filters": None,
    "user_rules": ["! note", "||ads.example.org^", ""],
}
INFO = {
    "upstream_dns": ["tls://1.1.1.1", "https://user:hunter2@dns.example.com/dns-query"],
    "cache_size": 4194304,
    "fallback_dns": [],
    "some_new_field": "ignored",
}


def adguard(monkeypatch, routes):
    import requests

    from app.collectors.dns import AdGuardCollector
    from app.config import SourceConfig

    def get(self, url, timeout=None):
        path = url.removeprefix("http://10.0.10.2:3000/control/")
        return FakeResponse(routes[path]) if path in routes else FakeResponse({}, 404)

    monkeypatch.setattr(requests.Session, "get", get)
    source = SourceConfig(
        name="ag", type="adguard_home", options={"url": "http://10.0.10.2:3000/", "username": "x"}
    )
    result = AdGuardCollector().collect(source)
    return next(e for e in result.entities if e.kind == "dns_server")


def test_adguard_server_with_lists_rules_and_settings(monkeypatch):
    clients = {
        "clients": [
            {
                "name": "tablet",
                "ids": ["10.0.10.70"],
                "use_global_settings": False,
                "filtering_enabled": True,
                "use_global_blocked_services": False,
                "blocked_services": ["tiktok"],
            }
        ],
        "auto_clients": [{"name": "found-by-itself", "ip": "10.0.10.71"}],
    }
    server = adguard(
        monkeypatch,
        {
            "rewrite/list": [],
            "filtering/status": STATUS,
            "dns_info": INFO,
            "clients": clients,
        },
    )
    a = server.attributes
    assert (server.name, a["product"], a["address"]) == ("ag", "AdGuard Home", "10.0.10.2")
    assert a["filters"]["block_lists"][0]["rules_count"] == 100
    assert a["filters"]["custom_rules"] == "! note\n||ads.example.org^"
    assert set(a["dns_settings"]) == {"upstream_dns", "cache_size"}
    client = a["dns_clients"]["clients"][0]
    assert client["own_settings"] is True and client["blocked_services"] == ["tiktok"]
    assert client["own_blocked_services"] is True
    assert "found-by-itself" not in str(a)
    assert "hunter2" not in str(a)
    assert "unreadable" not in a


def test_missing_parts_do_not_lose_the_records(monkeypatch):
    server = adguard(monkeypatch, {"rewrite/list": [], "dns_info": INFO, "clients": []})
    assert server.attributes["unreadable"] == ["filters", "dns_clients"]
    assert server.attributes["dns_settings"]["cache_size"] == 4194304


def test_list_updates_are_no_change_but_new_rules_are():
    from app.collectors.dns_settings import adguard_filters
    from app.core.analysis.diff import attributes_hash, diff_attributes

    old = {"filters": adguard_filters(STATUS)}
    updated = [{**STATUS["filters"][0], "rules_count": 120, "last_updated": "2026-12-02T04:00:00Z"}]
    new = {"filters": adguard_filters({**STATUS, "filters": updated})}
    assert old != new and attributes_hash(old) == attributes_hash(new)

    rules = [*STATUS["user_rules"][:2], "||new.example.org^"]
    new = {"filters": adguard_filters({**STATUS, "user_rules": rules, "filters": []})}
    diff = diff_attributes(old, new)
    assert "+||new.example.org^" in diff["filters.custom_rules"]["lines"]
    assert diff[f"filters.block_lists[{old['filters']['block_lists'][0]['name']}]"]["new"] is None


def test_very_long_rules_are_cut_with_a_note():
    from app.collectors.dns_settings import MAX_RULES, rules_text

    rules = [f"||host-{i}.example.org^" for i in range(20_000)]
    text = rules_text(rules)
    lines = text.splitlines()
    assert len(text) < MAX_RULES + 100
    assert lines[-1] == f"! Labdex: {len(rules) - len(lines) + 1} more lines not stored"
    assert rules_text(["", ""]) is None

    # The limit counts bytes, and a line that does not fit is left out as a whole.
    assert rules_text(["ü" * MAX_RULES, "b"]) == "! Labdex: 2 more lines not stored"


def test_pihole_lists_domains_and_groups():
    from app.collectors.dns_settings import pihole_filters, pihole_settings

    filters = pihole_filters(
        [
            {
                "address": "https://lists.example.com/hosts",
                "type": "block",
                "enabled": True,
                "groups": [0, 5],
                "comment": None,
                "number": 10,
                "date_updated": 1767000000,
            },
            {"address": "https://lists.example.com/ok", "type": "allow", "enabled": False},
        ],
        [{"domain": "x.example.com", "type": "deny", "kind": "exact", "enabled": True}],
        [{"id": 0, "name": "Default", "enabled": True}, {"id": 5, "name": "Kids", "enabled": True}],
    )
    assert filters["block_lists"][0]["groups"] == ["Default", "Kids"]
    assert [a["active"] for a in filters["allow_lists"]] == [False]
    assert filters["domains"][0]["action"] == "deny"
    settings = pihole_settings(
        {"upstreams": ["9.9.9.9"], "hosts": ["10.0.0.5 nas"], "dnssec": True}
    )
    assert settings == {"upstreams": ["9.9.9.9"], "dnssec": True}


def test_server_runs_on_the_machine_behind_its_address():
    def ent(kind, eid, **attrs):
        return ("s", CollectedEntity(kind=kind, external_id=eid, name=eid, attributes=attrs))

    machines = [
        ent("lxc", "102", ips=["10.0.10.2"]),
        ent("vm", "proxy", ips=["10.0.10.9"]),
        # Read over SSH by a name that leads to the proxy.
        ent("linux_host", "proxy-ssh", address="adguard.home.example"),
        ent("dns_record", "dns.lan", dns={"answers": ["10.0.10.2"]}),
        ent("dns_record", "adguard.home.example", dns={"answers": ["10.0.10.9"]}),
        ent("domain", "adguard.home.example"),
        # Some sources write a name with its final dot.
        ent("dns_record", "dotted.lan.", dns={"answers": ["10.0.10.2"]}),
        ent("dns_record", "dotted.home.example", dns={"answers": ["10.0.10.9"]}),
        ent("domain", "dotted.home.example."),
        ent("dns_record", "alias.lan", dns={"answers": ["dns.lan"]}),
        ent("dns_record", "public.lan", dns={"answers": ["adguard.home.example"]}),
        ent("dns_record", "loop-a.lan", dns={"answers": ["loop-b.lan"]}),
        ent("dns_record", "loop-b.lan", dns={"answers": ["loop-a.lan"]}),
    ]

    def runs_on(address):
        links = resolve_names([*machines, ent("dns_server", "ag", address=address)])
        return [to[2] for _, to, rel in links if rel == "runs_on"]

    assert runs_on("10.0.10.2") == ["102"]
    assert runs_on("dns.lan") == ["102"]
    assert runs_on("dns.lan.") == ["102"]
    assert runs_on("dotted.lan") == ["102"]
    assert runs_on("alias.lan") == ["102"]
    assert runs_on("loop-a.lan") == []
    # Behind a reverse proxy the name leads to the proxy, which is not where the server runs.
    assert runs_on("adguard.home.example") == []
    assert runs_on("dotted.home.example") == []
    assert runs_on("public.lan") == []
    assert runs_on("unknown.lan") == []


def test_runbook_and_export_tell_what_to_enter_again(session):
    from app.config import SourceConfig
    from app.core.output.export import build_export
    from app.core.scan.run import run_scan

    run_scan(session, [SourceConfig(name="demo", type="demo", options={})])
    files = build_export(session)
    for page in ("runbook/adguard.md", "handbook.html"):
        text = files[page]
        assert "Restore DNS server adguard-dns" in text
        assert "||telemetry.example.net^" in text
        assert "58214" not in text  # a reading, nothing to enter
    assert "||telemetry.example.net^\n" in files["dns_server/adguard-dns.md"]


def test_restore_plan_names_the_filter_switch_and_keeps_unreadable_parts():
    from app.collectors.dns_settings import adguard_filters
    from app.core.analysis.dns_server import keep_plan, restore_plan, unreadable_note

    off = {"filters": adguard_filters({**STATUS, "enabled": False}), "dns_settings": {"a": 1}}
    earlier = restore_plan(off)
    assert earlier["tables"][0]["rows"] == [{"key": "filtering_enabled", "value": False}]
    assert [t["key"] for t in restore_plan({"filters": {"groups": []}})["tables"]] == []
    assert unreadable_note(earlier) is None

    plan = restore_plan({"dns_settings": {"a": 2}, "unreadable": ["filters", "dns_clients"]})
    keep_plan(plan, earlier)
    assert [t["key"] for t in plan["tables"]] == ["filtering", "dns_settings", "block_lists"]
    assert plan["tables"][1]["rows"] == [{"key": "a", "value": 2}]  # what was read stays
    assert "||ads.example.org^" in plan["custom_rules"]
    assert unreadable_note(plan) == (
        "Labdex could not read: filters, dns_clients. Shown from an earlier scan: filters."
    )


def test_masking_a_long_rule_takes_no_time():
    from time import perf_counter

    from app.collectors.dns_settings import rules_text

    start = perf_counter()
    assert rules_text(["a" * 100_000, "token=hunter2"]) == "a" * 100_000 + "\ntoken=********"
    assert perf_counter() - start < 5  # quadratic: many minutes


def test_secrets_in_names_of_clients_and_groups_are_masked():
    from app.collectors.dns_settings import adguard_clients, pihole_filters

    secret = "kids https://user:hunter2@example.com"
    clients = adguard_clients({"clients": [{"name": secret}, {"name": "Living room TV"}]})
    filters = pihole_filters(
        [{"address": "https://lists.example.com/a.txt", "groups": [0, 1], "enabled": True}],
        [{"domain": "ads.example.org", "type": "deny", "groups": [1]}],
        [{"id": 0, "name": "Default"}, {"id": 1, "name": secret}],
    )
    assert "hunter2" not in str(clients) and "hunter2" not in str(filters)
    assert "Living room TV" in [c["name"] for c in clients]
    assert "Default" in [g["name"] for g in filters["groups"]]
    assert "Default" in filters["block_lists"][0]["groups"]
