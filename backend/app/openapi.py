"""Write the OpenAPI schema the UI types are generated from (#135).

uv run python -m app.openapi        # from backend/, then in frontend/: npm run api:types
"""

import json
from pathlib import Path
from typing import Any

from app.main import app

TARGET = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "openapi.json"


def schema() -> dict[str, Any]:
    """The schema without the app version, so a release does not change the file."""
    data = json.loads(json.dumps(app.openapi()))
    data["info"].pop("version", None)
    return data


if __name__ == "__main__":
    TARGET.write_text(json.dumps(schema(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {TARGET}")
