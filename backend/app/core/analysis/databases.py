"""Dump and restore commands for the database containers of a runbook.

Copying the files of a running database can give a broken backup, so the runbook says how to
dump it. The commands read passwords from the container's own environment: no value of it is
part of a command."""

from __future__ import annotations

import shlex
from typing import Any

INTRO = (
    "Copying the files of a running database can give a broken backup. Dump it regularly and "
    "keep the file with your backups. To restore, start the service with an empty data folder, "
    "then load the dump."
)

# Last part of an image name -> engine. Bitnami images use other paths and variables.
IMAGES = {
    "postgres": "postgres",
    "postgis": "postgres",
    "pgvector": "postgres",
    "pgvecto-rs": "postgres",
    "timescaledb": "postgres",
    "timescaledb-ha": "postgres",
    "mariadb": "mariadb",
    "mysql": "mysql",
    "mongo": "mongodb",
}


def image_name(reference: str) -> str:
    """The last part of an image name: "ghcr.io/acme/app:1.2" -> "app"."""
    return reference.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]


def engine(reference: str) -> str | None:
    return None if "bitnami" in reference else IMAGES.get(image_name(reference))


def _secret(env: dict[str, Any], *names: str) -> str:
    """A shell expression for the first of these variables the container has, also as a
    `_FILE` variable (Docker secrets)."""
    for name in names:
        if name in env:
            return f'"${name}"'
        if f"{name}_FILE" in env:
            return f'"$(cat "${name}_FILE")"'
    return f'"${names[0]}"'


def commands(kind: str, container: str, env: dict[str, Any]) -> dict[str, str]:
    """The engine, with the commands that dump every database and load the dump again."""
    if kind == "postgres":
        user = '"${POSTGRES_USER:-postgres}"'
        dump = f"pg_dumpall -U {user}"
        load = f"psql -U {user} -d postgres"
        suffix = "sql"
    elif kind in ("mariadb", "mysql"):
        names = ["MYSQL_ROOT_PASSWORD"]
        if kind == "mariadb":
            names.insert(0, "MARIADB_ROOT_PASSWORD")
        login = f"-uroot -p{_secret(env, *names)}"
        client = "mariadb" if kind == "mariadb" else "mysql"
        tool = "mariadb-dump" if kind == "mariadb" else "mysqldump"
        dump = f"{tool} {login} --all-databases"
        load = f"{client} {login}"
        suffix = "sql"
    else:
        login = ""
        if {"MONGO_INITDB_ROOT_USERNAME", "MONGO_INITDB_ROOT_USERNAME_FILE"} & env.keys():
            login = (
                f" --username {_secret(env, 'MONGO_INITDB_ROOT_USERNAME')}"
                f" --password {_secret(env, 'MONGO_INITDB_ROOT_PASSWORD')}"
                " --authenticationDatabase admin"
            )
        dump = f"mongodump --archive{login}"
        load = f"mongorestore --archive{login}"
        suffix = "archive"

    def run(flags: str, command: str) -> str:
        quoted = command.replace("'", "'\\''")
        return f"docker exec {flags}{shlex.quote(container)} sh -c '{quoted}'"

    file = shlex.quote(f"{container}.{suffix}")
    return {
        "container": container,
        "engine": kind,
        "dump": f"{run('', dump)} > {file}",
        "restore": f"{run('-i ', load)} < {file}",
    }
