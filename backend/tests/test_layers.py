"""Which package may import which, so that masking and the collectors stay independent of core/."""

import ast
from pathlib import Path

APP = Path(__file__).parents[1] / "app"
# Package or module -> what it must not import.
FORBIDDEN = {
    "app.masking": ["app"],
    "app.kinds": ["app"],
    # Also part of the agent on other Docker hosts, which needs neither config nor collectors.
    "app.compose_files": ["app.config", "app.collectors", "app.core", "app.api"],
    "app.agent": ["app.config", "app.collectors", "app.core", "app.api"],
    "app.collectors": ["app.core", "app.api"],
    "app.core.analysis": ["app.core.scan", "app.core.output", "app.core.pipeline", "app.api"],
    "app.core.scan": ["app.core.output", "app.core.pipeline", "app.api"],
    "app.core.output": ["app.core.scan", "app.core.pipeline", "app.api"],
}


def _inside(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def _imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert not node.level, f"{path} uses a relative import"
            found |= {node.module or ""} | {f"{node.module}.{a.name}" for a in node.names}
    return found


def test_packages_only_import_what_is_below_them():
    checked, wrong = set(), []
    for path in APP.rglob("*.py"):
        module = ".".join(path.relative_to(APP.parent).with_suffix("").parts)
        for package, forbidden in FORBIDDEN.items():
            if not _inside(module, package):
                continue
            checked.add(package)
            wrong += [
                f"{module} imports {name}"
                for name in _imports(path)
                if any(_inside(name, f) for f in forbidden)
            ]
    assert checked == set(FORBIDDEN)
    assert sorted(wrong) == []
