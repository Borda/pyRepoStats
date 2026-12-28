"""Check that cache updates preserve the last complete dump on failure."""

import os
from pathlib import Path
from unittest import mock

import pytest

from repo_stats.data_io import save_data


def test_serialization_failure_preserves_cache(tmp_path: Path) -> None:
    """A partially serialized update must leave the previous dump intact."""
    cache = Path(save_data({"item": "café"}, str(tmp_path), "owner/repo"))
    original = cache.read_bytes()
    assert "café" in original.decode("utf-8")

    with pytest.raises(TypeError, match="not JSON serializable"):
        save_data({"item": "new", "invalid": object()}, str(tmp_path), "owner/repo")

    assert cache.read_bytes() == original
    assert list(tmp_path.iterdir()) == [cache]


@mock.patch("repo_stats.data_io.os.replace", autospec=True, side_effect=PermissionError("denied"))
def test_failed_replace_preserves_cache(replace, tmp_path: Path) -> None:
    """A failed replacement must also clean up the completed temporary file."""
    cache = tmp_path / "dump-_owner-repo.json"
    original = b'{"item": "old"}'
    cache.write_bytes(original)

    with pytest.raises(PermissionError, match="denied"):
        save_data({"item": "new"}, str(tmp_path), "owner/repo")

    replace.assert_called_once_with(mock.ANY, cache.resolve())
    assert cache.read_bytes() == original
    assert list(tmp_path.iterdir()) == [cache]


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX modes and links")
def test_save_keeps_mode_and_link_of_cache(tmp_path: Path) -> None:
    """A private or linked cache stays private and linked after an update."""
    real = tmp_path / "real.json"
    real.write_text("{}", encoding="utf-8")
    real.chmod(0o600)
    folder = tmp_path / "out"
    folder.mkdir()
    link = folder / "dump-_owner-repo.json"
    link.symlink_to(real)

    save_data({"item": "new"}, str(folder), "owner/repo")

    assert link.is_symlink()
    assert "new" in real.read_text(encoding="utf-8")
    assert real.stat().st_mode & 0o777 == 0o600
