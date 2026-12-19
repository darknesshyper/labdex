"""A data directory Labdex cannot write to fails with a fix, not a SQLite traceback."""

import os

import pytest

from app.db import DataDirError, check_data_dir


def test_writable_dir_passes(tmp_path):
    check_data_dir(tmp_path / "data")
    assert (tmp_path / "data").is_dir()


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="root can write anywhere")
def test_read_only_dir_explains_chown(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o555)
    try:
        with pytest.raises(DataDirError, match="chown"):
            check_data_dir(data)
    finally:
        data.chmod(0o755)


def test_unwritable_dir_message(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "access", lambda *a, **k: False)
    with pytest.raises(DataDirError, match=r"not writable.*chown -R"):
        check_data_dir(tmp_path)
