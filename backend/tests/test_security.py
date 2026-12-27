from datetime import UTC, datetime

from app.core.analysis.security import container_findings

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def kinds(attrs, routed=False):
    return {f[1]: f for f in container_findings(attrs, routed, NOW)}


def test_privileged_socket_and_host_network():
    found = kinds(
        {
            "runtime": {"privileged": True},
            "network": {"networks": ["host"]},
            "storage": {
                "binds": [
                    {"source": "/var/run/docker.sock", "target": "/var/run/docker.sock"},
                    {"source": "/run/docker.sock", "target": "/sock", "read_only": True},
                ]
            },
        }
    )
    assert found["privileged"][0] == "high"
    assert found["docker_socket"][3] == {"target": "/var/run/docker.sock"}
    assert found["host_network"][0] == "medium"
    assert len([f for f in container_findings({"storage": {"binds": []}}, False, NOW)]) == 0


def test_sensitive_mounts():
    writable = kinds({"storage": {"binds": [{"source": "/", "target": "/host"}]}})
    assert writable["sensitive_mount"][0] == "high"
    assert writable["sensitive_mount"][3] == {"source": "/", "target": "/host"}

    for source in ("/etc", "/root", "/boot", "/var/lib/docker"):
        found = kinds({"storage": {"binds": [{"source": source, "target": "/mnt"}]}})
        assert found["sensitive_mount"][0] == "medium"
        assert found["sensitive_mount"][3] == {"source": source, "target": "/mnt"}

    # A trailing slash still names the same folder.
    trailing = {"storage": {"binds": [{"source": "/etc/", "target": "/mnt"}]}}
    assert "sensitive_mount" in kinds(trailing)
    # Read-only mounts and folders below the sensitive paths are harmless.
    read_only = {"storage": {"binds": [{"source": "/etc", "target": "/mnt", "read_only": True}]}}
    assert kinds(read_only) == {}
    below = {"storage": {"binds": [{"source": "/etc/localtime", "target": "/etc/localtime"}]}}
    assert kinds(below) == {}


def test_ports_depend_on_proxy_route():
    attrs = {
        "network": {
            "ports": [
                "0.0.0.0:8080->80/tcp",
                ":::8080->80/tcp",
                "127.0.0.1:9000->9000/tcp",
                "0.0.0.0:443->443/tcp",
                "0.0.0.0:22->22/tcp",
            ]
        }
    }
    assert kinds(attrs)["open_port"][3] == {"ports": "22, 8080"}
    routed = kinds(attrs, routed=True)
    assert "open_port" not in routed
    assert routed["proxy_bypass"][0] == "low"
    assert kinds({"network": {"ports": ["127.0.0.1:9000->9000/tcp", "80/tcp"]}}) == {}


def test_image_pinning_and_age():
    assert "unpinned_image" in kinds({"image": {"reference": "nginx"}})
    assert "unpinned_image" in kinds({"image": {"reference": "ghcr.io/a/b:latest"}})
    assert "unpinned_image" in kinds({"image": {"reference": "registry:5000/app"}})
    assert kinds({"image": {"reference": "nginx:1.27"}}) == {}
    assert kinds({"image": {"reference": "nginx:latest@sha256:abc"}}) == {}

    old = kinds({"image": {"reference": "a:1", "created": "2024-05-01T10:00:00Z"}})
    assert old["old_image"][3] == {"date": "2024-05-01"}
    assert kinds({"image": {"reference": "a:1", "created": "2026-06-01T10:00:00"}}) == {}
    assert kinds({"image": {"reference": "a:1", "created": "garbage"}}) == {}


def test_security_api_on_demo(client):
    findings = client.get("/api/security").json()
    assert findings
    assert {f["entity"]["kind"] for f in findings} == {"container", "vm", "lxc", "domain"}
    order = {"high": 0, "medium": 1, "low": 2}
    assert [order[f["severity"]] for f in findings] == sorted(
        order[f["severity"]] for f in findings
    )
    bypass = next(f for f in findings if f["kind"] == "proxy_bypass")
    assert bypass["entity"]["name"] == "immich-server"

    detail = client.get(f"/api/entities/{bypass['entity']['id']}").json()
    assert {f["kind"] for f in detail["findings"]} >= {"proxy_bypass"}
