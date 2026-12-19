import io
import os
import subprocess
import zipfile

from sqlmodel import Session

from app import db
from app.core.export import build_export, git_publish, write_export


def _files(client):
    with Session(db.get_engine()) as session:
        return build_export(session)


def test_export_pages_overview_and_notes(client):
    topo = client.get("/api/topology").json()
    vw = next(n for n in topo["nodes"] if n["name"] == "vaultwarden")
    client.put(f"/api/entities/{vw['id']}/note", json={"markdown": "Backup: nightly"})

    files = _files(client)
    overview = files["README.md"]
    assert "```mermaid" in overview
    assert "flowchart LR" in overview
    pages = [
        p
        for p in files
        if p.endswith(".md")
        and p not in ("README.md", "network.md")
        and not p.startswith("runbook/")
    ]
    assert "## IP addresses" in files["network.md"]
    assert "(network.md)" in overview
    assert len(pages) == len(topo["nodes"])

    page = next(c for p, c in files.items() if p == "container/vaultwarden.md")
    assert "Backup: nightly" in page
    assert "](../" in page  # relations link to other pages

    immich = next(c for p, c in files.items() if p.startswith("compose_project/immich"))
    assert "DB_PASSWORD: '********'" in immich
    assert "SECRET_PASSWORD" not in "".join(files.values())


def test_export_zip_endpoint(client):
    r = client.get("/api/export.zip")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "labdex/README.md" in names


def test_write_export_removes_only_stale_generated_files(tmp_path):
    (tmp_path / "own.md").write_text("mine")
    write_export({"README.md": "a", "host/old.md": "x"}, tmp_path)
    write_export({"README.md": "b"}, tmp_path)
    assert not (tmp_path / "host/old.md").exists()
    assert (tmp_path / "own.md").read_text() == "mine"
    assert (tmp_path / "README.md").read_text() == "b"


def _git(*args, cwd):
    env = {k: v for k, v in os.environ.items() if k != "GIT_DIR"}
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env
    ).stdout


def test_write_export_refuses_foreign_files_and_symlinks(tmp_path):
    import pytest

    (tmp_path / "README.md").write_text("mine")
    with pytest.raises(RuntimeError, match="did not write"):
        write_export({"README.md": "generated"}, tmp_path)
    assert (tmp_path / "README.md").read_text() == "mine"

    out = tmp_path / "out"
    write_export({"README.md": "a", "host/old.md": "x"}, out)
    (out / "own.md").write_text("mine")
    (out / "host/old.md").unlink()
    (out / "host/old.md").symlink_to(out / "own.md")
    write_export({"README.md": "b"}, out)  # removes the stale link, not its target
    assert (out / "own.md").read_text() == "mine"
    assert not (out / "host/old.md").is_symlink()


def test_git_publish_commits_and_pushes_only_the_export(tmp_path, monkeypatch):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True, capture_output=True)
    _git("config", "user.email", "me@example.com", cwd=work)
    _git("config", "user.name", "Me", cwd=work)
    docs = work / "docs"
    # Unrelated work in the same repository: one staged, one not.
    (work / "notes.txt").write_text("draft")
    (work / "staged.txt").write_text("staged")
    _git("add", "staged.txt", cwd=work)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))  # must be ignored

    touched = write_export({"README.md": "hello", "host/a.md": "a"}, docs)
    assert git_publish(docs, touched, "Update docs", push=False) == "committed"
    committed = _git("show", "--name-only", "--format=", "HEAD", cwd=work).split()
    assert sorted(committed) == ["docs/.labdex-export", "docs/README.md", "docs/host/a.md"]
    assert "staged.txt" in _git("diff", "--cached", "--name-only", cwd=work)

    touched = write_export({"README.md": "hello"}, docs)  # no change in README, a.md removed
    touched_again = write_export({"README.md": "hello"}, docs)
    assert git_publish(docs, touched, "Update docs", push=False) == "committed"
    assert git_publish(docs, touched_again, "Update docs", push=False) == "unchanged"

    _git("push", "-q", "-u", "origin", "HEAD", cwd=work)
    touched = write_export({"README.md": "hello again"}, docs)
    assert git_publish(docs, touched, "Update docs", push=True) == "pushed"
    log = _git("log", "--format=%s", cwd=remote)
    assert log.count("Update docs") == 3


def test_git_publish_reports_a_locked_index(tmp_path):
    import pytest

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    touched = write_export({"README.md": "x"}, tmp_path / "docs")
    (tmp_path / ".git" / "index.lock").write_text("")
    with pytest.raises(RuntimeError, match="git add failed"):
        git_publish(tmp_path / "docs", touched, "x", push=False)


def test_git_publish_requires_working_copy(tmp_path):
    import pytest

    with pytest.raises(RuntimeError, match="not a Git working copy"):
        git_publish(tmp_path, ["README.md"], "x", push=False)


def test_scan_errors_hide_url_credentials():
    from app.core.masking import mask_url_credentials

    text = "caddy: 401 Client Error for url: https://admin:s3cret@caddy:2019/config/"
    assert "s3cret" not in mask_url_credentials(text)
    assert "https://********@caddy:2019/config/" in mask_url_credentials(text)


def test_partial_scan_keeps_pages_it_did_not_see(tmp_path):
    write_export({"README.md": "a", "host/old.md": "x"}, tmp_path)
    write_export({"README.md": "b"}, tmp_path, remove_stale=False)
    assert (tmp_path / "host/old.md").exists()
    write_export({"README.md": "c"}, tmp_path)  # a complete scan retires it
    assert not (tmp_path / "host/old.md").exists()


def test_broken_export_settings_do_not_break_the_scan(session):
    from app.core.export import export_after_scan

    def broken():
        raise ValueError("export.dir: invalid")

    export_after_scan(session, broken)  # logs, does not raise


def test_git_publish_retries_an_undelivered_push(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True, capture_output=True)
    _git("config", "user.email", "me@example.com", cwd=work)
    _git("config", "user.name", "Me", cwd=work)
    touched = write_export({"README.md": "v1"}, work / "docs")
    assert git_publish(work / "docs", touched, "Update docs", push=False) == "committed"
    _git("push", "-q", "-u", "origin", "HEAD", cwd=work)
    touched = write_export({"README.md": "v2"}, work / "docs")
    assert git_publish(work / "docs", touched, "Update docs", push=False) == "committed"
    # The push of v2 "failed"; the next export has nothing new but still delivers it.
    touched = write_export({"README.md": "v2"}, work / "docs")
    assert git_publish(work / "docs", touched, "Update docs", push=True) == "unchanged"
    assert _git("log", "--format=%s", cwd=remote).count("Update docs") == 2


def test_url_credentials_with_at_sign_in_password_are_masked_whole():
    from app.core.masking import mask_url_credentials

    out = mask_url_credentials("http://user@example.invalid:pa@ss@host.invalid:81/api x@y")
    assert out == "http://********@host.invalid:81/api x@y"
    assert (
        mask_url_credentials("see https://host.invalid/a?b=c@d")
        == "see https://host.invalid/a?b=c@d"
    )
