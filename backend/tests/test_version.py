import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def test_health_reports_the_pyproject_version():
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected = tomllib.loads(pyproject.read_text())["project"]["version"]
    with TestClient(app) as c:
        assert c.get("/api/health").json() == {"status": "ok", "version": expected}
