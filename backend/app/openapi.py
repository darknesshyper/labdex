"""Write the OpenAPI schema the UI types are generated from (#135).

uv run python -m app.openapi        # from backend/, then in frontend/: npm run api:types
"""

import json
from pathlib import Path
from typing import Any

from app.main import app

TARGET = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "openapi.json"


# OpenAPI requires info.version. A fixed value instead of the app version keeps the file
# unchanged by a release; the contract is checked by the generated types, not by this number.
CONTRACT_VERSION = "1"


def schema() -> dict[str, Any]:
    """The app's schema with a fixed version, so a release does not change the file."""
    data = json.loads(json.dumps(app.openapi()))
    data["info"]["version"] = CONTRACT_VERSION
    return data


if __name__ == "__main__":
    TARGET.write_text(json.dumps(schema(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {TARGET}")
