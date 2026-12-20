"""One vocabulary for kinds and relations, one parser for Docker's port format (#134)."""

import re
from pathlib import Path

import pytest
import yaml

from app.core.kinds import Kind, PublishedPort, Rel, parse_published

ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.0.0.0:8080->80/tcp", PublishedPort("0.0.0.0", 8080, 80, "tcp")),
        ("[::]:53->53/udp", PublishedPort("::", 53, 53, "udp")),
        ("127.0.0.1:5432->5432", PublishedPort("127.0.0.1", 5432, 5432, "tcp")),
        (":9000->9000/tcp", PublishedPort("", 9000, 9000, "tcp")),
        ("80/tcp", None),
        ("0.0.0.0:http->80/tcp", None),
    ],
)
def test_parse_published(text, expected):
    assert parse_published(text) == expected


def test_demo_uses_known_kinds_and_relations():
    demo = yaml.safe_load((ROOT / "demo" / "homelab.yaml").read_text())
    assert {e["kind"] for e in demo["entities"]} <= set(Kind)
    assert {r["type"] for r in demo["relations"]} <= set(Rel)


def test_every_kind_has_a_ui_entry():
    ts = (ROOT / "frontend" / "src" / "lib" / "kinds.ts").read_text()
    missing = [k for k in Kind if not re.search(rf"\b{k}\s*:", ts)]
    assert missing == []


def test_values_stay_plain_strings():
    assert Kind.VM == "vm" and f"{Rel.RUNS_ON}" == "runs_on"
