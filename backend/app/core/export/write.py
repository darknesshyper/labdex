"""Writing the export to a folder, only touching files Labdex wrote itself, or as a zip."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from app.core.kinds import Kind

MANIFEST = ".labdex-export"


def export_zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in sorted(files.items()):
            zf.writestr(f"labdex/{path}", content)
    return buffer.getvalue()


def write_export(files: dict[str, str], target: Path, remove_stale: bool = True) -> list[str]:
    """Write the files into `target` and remove files of the previous export that are gone.

    Labdex only touches files it wrote itself (listed in the manifest): an existing file it
    does not own stops the export, and symlinks are never followed. Without `remove_stale`,
    pages that are gone are kept, except those of devices entered by hand. Returns every path that
    was written or removed, relative to `target`."""
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    manifest = target / MANIFEST
    previous = (
        {p for p in manifest.read_text(encoding="utf-8").split("\n") if p}
        if manifest.is_file() and not manifest.is_symlink()
        else set()
    )

    def inside(rel: str) -> Path:
        path = target / rel
        # Check the folder, not the leaf: a symlinked leaf must not redirect to its target.
        if not path.parent.resolve().is_relative_to(root) or ".." in Path(rel).parts:
            raise RuntimeError(f"{rel} lies outside the export folder")
        return path

    foreign = [
        rel
        for rel in sorted(files)
        if rel not in previous and (inside(rel).exists() or inside(rel).is_symlink())
    ]
    if foreign:
        raise RuntimeError(
            f"{target} already contains files Labdex did not write ({', '.join(foreign[:5])}); "
            "use an empty folder or a subfolder for the export"
        )

    touched: list[str] = []
    gone = sorted(previous - set(files))
    # Devices come from no source, so a page that is missing here was deleted by the user.
    device = f"{Kind.DEVICE.value}/"
    kept = [p for p in gone if not (remove_stale or p.startswith(device))]
    for stale in (p for p in gone if remove_stale or p.startswith(device)):
        path = inside(stale)
        if path.is_symlink() or path.is_file():
            path.unlink()  # removes the link itself, never what it points to
            touched.append(stale)
    for rel, content in files.items():
        path = inside(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        path.write_text(content, encoding="utf-8")
        touched.append(rel)
    if manifest.is_symlink():
        manifest.unlink()
    # Kept pages stay owned by Labdex, so a later complete scan can still retire them.
    manifest.write_text("\n".join(sorted({*files, *kept})) + "\n", encoding="utf-8")
    return [*touched, MANIFEST]


# Variables that would point git at another repository than the export folder.
