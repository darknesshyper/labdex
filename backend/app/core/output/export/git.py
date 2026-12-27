"""Committing (and pushing) the exported files in their Git clone."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from app.core.output.export.write import MANIFEST

_GIT_LOCATION_VARS = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
}


def git_publish(target: Path, paths: list[str], message: str, push: bool) -> str:
    """Commit the export in an existing Git working copy and optionally push it.

    Only `paths` (what `write_export` touched) are staged and committed; other changes in the
    working copy, staged or not, stay out of the commit. Returns 'unchanged', 'committed' or
    'pushed'. Credentials come from the working copy's own setup (SSH key or credential
    helper), never from Labdex."""
    env = {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_VARS}

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "--literal-pathspecs", "-C", str(target), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )

    def run(*args: str) -> subprocess.CompletedProcess:
        result = git(*args)
        if result.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {result.stderr.strip()}")
        return result

    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        raise RuntimeError(
            f"{target} is not a Git working copy; run 'git clone' or 'git init' there first"
        )
    # A removed file that Git never tracked has nothing to commit and would break the pathspec.
    tracked = set(run("ls-files", "-z", "--", *paths).stdout.split("\0"))
    paths = [p for p in paths if (target / p).exists() or p in tracked]
    run("add", "-A", "--", *paths)
    # If an earlier commit failed, `paths` no longer names the pages removed back then. The last
    # committed manifest still does. Their removal may already be staged, so `add` can't take them.
    manifest = target / MANIFEST
    committed = git("show", f"HEAD:./{MANIFEST}")  # fails before the first commit
    if committed.returncode == 0 and manifest.is_file():
        gone = set(committed.stdout.split("\n")) - set(manifest.read_text("utf-8").split("\n"))
        in_head = set(run("ls-tree", "-r", "-z", "--name-only", "HEAD").stdout.split("\0"))
        paths += sorted(p for p in (gone & in_head) - set(paths) if not (target / p).exists())
    diff = git("diff", "--cached", "--quiet", "--", *paths)
    if diff.returncode == 0:
        if push:
            # An earlier push may have failed after its commit; deliver it now.
            run("push", "-q")
        return "unchanged"
    if diff.returncode != 1:
        raise RuntimeError(f"git diff failed: {diff.stderr.strip()}")
    # The working copy's own identity wins; Labdex only fills in when none is configured.
    identity = (
        []
        if git("config", "user.email").stdout.strip()
        else ["-c", "user.name=Labdex", "-c", "user.email=labdex@localhost"]
    )
    run(*identity, "commit", "-q", "-m", message, "--", *paths)
    if not push:
        return "committed"
    run("push", "-q")
    return "pushed"
