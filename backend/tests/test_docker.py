from app.collectors.docker import (
    compose_dependencies,
    container_entity,
    parse_depends_on,
)
from app.masking import MASK

IMAGE = {
    "RepoDigests": ["mariadb@sha256:abc"],
    "Created": "2021-08-01T00:00:00Z",
    "Config": {
        "Env": ["PATH=/usr/bin", "GOSU_VERSION=1.13", "MARIADB_MAJOR=10.6"],
        "Cmd": ["mariadbd"],
        "Entrypoint": ["docker-entrypoint.sh"],
    },
}


def inspect(name="wordpress-db-1", service="db", depends=None):
    labels = {
        "com.docker.compose.project": "wordpress",
        "com.docker.compose.service": service,
        "com.docker.compose.project.config_files": "/srv/wordpress/compose.yml",
    }
    if depends:
        labels["com.docker.compose.depends_on"] = depends
    return {
        "Name": f"/{name}",
        "RestartCount": 3,
        "Config": {
            "Image": "mariadb:10.6.4-focal",
            "Env": [
                "PATH=/usr/bin",
                "GOSU_VERSION=1.13",
                "MARIADB_MAJOR=10.6",
                "MYSQL_DATABASE=wordpress",
                "MYSQL_ROOT_PASSWORD=secret",
            ],
            "Cmd": ["mariadbd"],
            "Entrypoint": ["docker-entrypoint.sh"],
            "Labels": labels,
        },
        "State": {"Status": "running", "Health": {"Status": "healthy"}},
        "HostConfig": {
            "RestartPolicy": {"Name": "always"},
            "Devices": [
                {
                    "PathOnHost": "/dev/ttyUSB0",
                    "PathInContainer": "/dev/ttyUSB0",
                    "CgroupPermissions": "rwm",
                },
                {
                    "PathOnHost": "/dev/dri",
                    "PathInContainer": "/dev/dri",
                    "CgroupPermissions": "rwm",
                },
            ],
            "CapAdd": ["SYS_ADMIN", "NET_ADMIN"],
            "Memory": 0,
            "NanoCpus": 1500000000,
        },
        "NetworkSettings": {
            "Ports": {"3306/tcp": None, "8080/tcp": [{"HostIp": "", "HostPort": "8080"}]},
            "Networks": {"wordpress_default": {}},
        },
        "Mounts": [
            {
                "Type": "volume",
                "Name": "wordpress_db_data",
                "Destination": "/var/lib/mysql",
                "RW": True,
            },
            {"Type": "bind", "Source": "/srv/conf", "Destination": "/etc/mysql", "RW": False},
        ],
    }


def test_devices_and_capabilities_only_when_set():
    """Without them the keys are missing, so existing containers don't all show up as changed."""
    for host_config in ({}, {"Devices": None, "CapAdd": None}, {"Devices": [], "CapAdd": []}):
        attrs = inspect()
        attrs["HostConfig"] = host_config
        runtime = container_entity(attrs).attributes["runtime"]
        assert "devices" not in runtime
        assert "cap_add" not in runtime


def test_device_with_another_path_and_fewer_permissions():
    attrs = inspect()
    attrs["HostConfig"]["Devices"] = [
        {
            "PathOnHost": "/dev/ttyACM0",
            "PathInContainer": "/dev/zigbee",
            "CgroupPermissions": "r",
        }
    ]
    runtime = container_entity(attrs).attributes["runtime"]
    assert runtime["devices"] == ["/dev/ttyACM0:/dev/zigbee:r"]


def test_only_user_set_env_vars_remain():
    e = container_entity(inspect(), IMAGE)
    assert e.attributes["config"]["env"] == {
        "MYSQL_DATABASE": "wordpress",
        "MYSQL_ROOT_PASSWORD": MASK,
    }
    assert e.attributes["config"]["env_filtered"] is True


def test_without_image_access_env_is_kept_and_flagged():
    e = container_entity(inspect())
    assert "PATH" in e.attributes["config"]["env"]
    assert e.attributes["config"]["env_filtered"] is False


def test_sections():
    a = container_entity(inspect(), IMAGE).attributes
    assert a["image"] == {
        "reference": "mariadb:10.6.4-focal",
        "digest": "mariadb@sha256:abc",
        "created": "2021-08-01T00:00:00Z",
    }
    assert a["runtime"]["health"] == "healthy"
    assert a["runtime"]["restart_count"] == 3
    assert a["runtime"]["command"] is None  # same as image default
    assert a["runtime"]["cpu_limit"] == 1.5
    assert a["runtime"]["devices"] == ["/dev/dri:/dev/dri", "/dev/ttyUSB0:/dev/ttyUSB0"]
    assert a["runtime"]["cap_add"] == ["NET_ADMIN", "SYS_ADMIN"]
    assert a["runtime"]["memory_limit_bytes"] is None
    assert a["network"]["ports"] == ["0.0.0.0:8080->8080/tcp"]
    assert a["network"]["exposed_only"] == ["3306/tcp"]
    assert a["storage"]["volumes"] == [
        {"name": "wordpress_db_data", "target": "/var/lib/mysql", "read_only": False}
    ]
    assert a["storage"]["binds"] == [
        {"source": "/srv/conf", "target": "/etc/mysql", "read_only": True}
    ]


def test_every_digest_is_kept_if_an_image_has_several():
    image = {**IMAGE, "RepoDigests": ["mariadb@sha256:b", "mariadb@sha256:a"]}
    stored = container_entity(inspect(), image).attributes["image"]
    assert stored["digests"] == ["mariadb@sha256:a", "mariadb@sha256:b"]


def test_parse_depends_on():
    assert parse_depends_on("db:service_started:false,redis:service_healthy:true") == [
        "db",
        "redis",
    ]
    assert parse_depends_on(None) == []


def test_compose_dependencies_link_services_in_same_project():
    db = container_entity(inspect(), IMAGE)
    wp = container_entity(
        inspect(
            name="wordpress-wordpress-1", service="wordpress", depends="db:service_started:false"
        ),
        IMAGE,
    )
    rels = compose_dependencies([(db, {}), (wp, {})])
    assert [(r.from_key, r.to_key, r.type) for r in rels] == [(wp.key, db.key, "depends_on")]


def test_labdex_labels_become_docs_section():
    from app.collectors.docker import docs_from_labels, is_ignored

    attrs = inspect()
    attrs["Config"]["Labels"].update(
        {
            "labdex.description": " Blog database ",
            "labdex.url": "https://blog.lan",
            "labdex.api_token": "s3cret",
            "labdex.empty": "  ",
            "labdex.ignore": "false",
        }
    )
    docs = container_entity(attrs, IMAGE).attributes["docs"]
    assert docs == {"api_token": MASK, "description": "Blog database", "url": "https://blog.lan"}
    assert "docs" not in container_entity(inspect(), IMAGE).attributes
    assert docs_from_labels({"labdex.": "x"}) == {}
    assert not is_ignored(attrs)
    attrs["Config"]["Labels"]["labdex.ignore"] = "True"
    assert is_ignored(attrs)
