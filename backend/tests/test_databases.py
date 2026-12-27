"""Dump and restore commands for database containers."""

import pytest

from app.core.analysis.databases import commands, engine


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("postgres:16-alpine", "postgres"),
        ("ghcr.io/immich-app/postgres:14@sha256:abc", "postgres"),
        ("registry.local:5000/mariadb", "mariadb"),
        ("mysql:8", "mysql"),
        ("mongo:7", "mongodb"),
        ("bitnami/postgresql:16", None),
        ("mongo-express:1", None),
        ("nginx:latest", None),
        ("sha256:0123", None),
    ],
)
def test_engine_by_image_name(reference, expected):
    assert engine(reference) == expected


def test_commands_name_variables_and_never_values():
    found = commands("mariadb", "db", {"MYSQL_ROOT_PASSWORD": "hunter2"})
    assert found["dump"] == (
        "docker exec db sh -c 'mariadb-dump -uroot -p\"$MYSQL_ROOT_PASSWORD\" --all-databases' "
        "> db.sql"
    )
    assert found["restore"].startswith("docker exec -i db ")
    assert "hunter2" not in str(found)


def test_password_from_a_secret_file_and_mongo_without_login():
    found = commands("mysql", "db", {"MYSQL_ROOT_PASSWORD_FILE": "/run/secrets/db"})
    assert '-p"$(cat "$MYSQL_ROOT_PASSWORD_FILE")"' in found["dump"]
    assert (
        commands("mongodb", "m", {})["dump"]
        == "docker exec m sh -c 'mongodump --archive' > m.archive"
    )
