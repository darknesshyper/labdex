import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import db


@pytest.fixture(autouse=True)
def no_handshakes(monkeypatch):
    """Tests never touch the network: every domain looks unreachable unless a test says so."""

    def unreachable(host):
        raise OSError("no network in tests")

    monkeypatch.setattr("app.collectors.certificates.fetch", unreachable)


@pytest.fixture
def engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:  # the schema is current: no migration to run on startup
        command.stamp(db.alembic_config(conn), "head")
    db.set_engine(engine)
    return engine


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


@pytest.fixture
def client(engine, monkeypatch):
    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "demo", True)
    monkeypatch.setattr(settings, "scan_interval_hours", 0)
    # The UI sends this header with every request; tests about it override it.
    with TestClient(app, headers={"X-Labdex-CSRF": "1"}) as c:
        yield c
