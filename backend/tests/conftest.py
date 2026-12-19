import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import db


@pytest.fixture
def engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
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
