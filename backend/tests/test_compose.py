from pathlib import Path

from app.collectors.base import CollectedEntity
from app.collectors.docker import compose_projects
from app.compose_files import map_path, mask_compose, read_compose_file
from app.masking import MASK

COMPOSE = """
services:
  db:
    image: mariadb:10.6
    environment:
      MYSQL_ROOT_PASSWORD: hunter2
      MYSQL_DATABASE: wordpress
  app:
    image: wordpress
    environment:
      - WORDPRESS_DB_PASSWORD=hunter2
      - WORDPRESS_DB_HOST=db
    labels:
      traefik.http.middlewares.auth.basicauth.users: "admin:$$apr1$$xyz"
"""


def test_map_path_windows_case_insensitive():
    m = {"C:\\Users\\david": "/hostfs/david"}
    assert map_path("c:\\users\\david\\wordpress\\docker-compose.yml", m) == Path(
        "/hostfs/david/wordpress/docker-compose.yml"
    )
    assert map_path("D:\\other\\compose.yml", m) is None
    # Keys written with doubled backslashes or forward slashes work too.
    for key in ("C:\\\\Users\\\\david", "C:/Users/david", "c:/users/david/"):
        assert map_path("C:\\Users\\david\\x.yml", {key: "/h"}) == Path("/h/x.yml")


def test_map_path_longest_prefix_and_no_partial_match():
    m = {"/srv": "/a", "/srv/immich": "/b"}
    assert map_path("/srv/immich/compose.yaml", m) == Path("/b/compose.yaml")
    assert map_path("/srv2/compose.yaml", m) is None


def test_mask_compose_hides_all_secrets():
    out = mask_compose(COMPOSE)
    assert "hunter2" not in out
    assert "apr1" not in out
    assert "MYSQL_DATABASE: wordpress" in out
    assert "WORDPRESS_DB_HOST=db" in out
    assert out.count(MASK) == 3


def test_read_compose_file(tmp_path):
    (tmp_path / "wp").mkdir()
    (tmp_path / "wp" / "compose.yml").write_text(COMPOSE)
    m = {"C:\\Users\\david": str(tmp_path)}
    ok = read_compose_file("C:\\Users\\david\\wp\\compose.yml", m)
    assert ok["error"] is None and "hunter2" not in ok["content"]
    assert read_compose_file("C:\\Users\\david\\nope.yml", m)["error"] == "not_found"
    assert read_compose_file("/elsewhere/compose.yml", m)["error"] == "not_mounted"


def test_invalid_yaml_is_never_stored(tmp_path):
    (tmp_path / "compose.yml").write_text("services: [unclosed\n  PASSWORD: hunter2")
    entry = read_compose_file("/srv/compose.yml", {"/srv": str(tmp_path)})
    assert entry == {"path": "/srv/compose.yml", "content": None, "error": "invalid_yaml"}


def test_compose_projects_one_entity_per_project(tmp_path):
    def container(name, project):
        return CollectedEntity(
            "container",
            name,
            name,
            {
                "compose": {
                    "project": project,
                    "file": "/srv/x/compose.yml",
                    "working_dir": "/srv/x",
                }
            },
        )

    containers = [container("a", "wp"), container("b", "wp"), container("c", None)]
    projects, rels = compose_projects(containers, lambda path: read_compose_file(path, {}))
    assert [p.name for p in projects] == ["wp"]
    assert projects[0].attributes["files"][0]["error"] == "no_path_map"
    assert [(r.from_key[1], r.to_key, r.type) for r in rels] == [
        ("a", ("compose_project", "wp"), "member_of"),
        ("b", ("compose_project", "wp"), "member_of"),
    ]


def test_service_blocks_across_override_files():
    from app.core.analysis.compose import service_blocks

    base = {
        "path": "/a/compose.yml",
        "content": "services:\n  db:\n    image: x\n  app:\n    image: y\n",
        "error": None,
    }
    override = {
        "path": "/a/compose.override.yml",
        "content": "services:\n  app:\n    ports: ['80:80']\n",
        "error": None,
    }
    result = service_blocks([base, override], "app")
    assert result["reason"] is None
    assert [b["path"] for b in result["blocks"]] == ["/a/compose.yml", "/a/compose.override.yml"]
    assert result["blocks"][0]["yaml"] == "app:\n  image: y\n"
    assert service_blocks([base], "nope") == {"blocks": [], "reason": "service_not_found"}
    missing = {"path": "/a/compose.yml", "content": None, "error": "not_mounted"}
    assert service_blocks([missing], "app") == {"blocks": [], "reason": "not_mounted"}


def test_service_block_of_a_file_whose_services_are_not_a_mapping():
    from app.core.analysis.compose import service_blocks

    # Docker refuses such a file, but it can be saved while the container still runs.
    files = [{"path": "/srv/compose.yaml", "content": mask_compose("services: [app]\n")}]
    assert service_blocks(files, "app") == {"blocks": [], "reason": "service_not_found"}
