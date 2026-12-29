"""Check that cache updates preserve the last complete dump on failure."""

import os
import shutil
from collections.abc import Callable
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


@pytest.mark.parametrize(
    "mode",
    [
        pytest.param(0o644, id="writable"),
        pytest.param(0o444, id="read-only"),  # Windows refuses to delete a file with this mode
    ],
)
@mock.patch("repo_stats.data_io.os.replace", autospec=True, side_effect=PermissionError("denied"))
def test_failed_replace_preserves_cache(replace, tmp_path: Path, mode: int) -> None:
    """A failed replacement must also clean up the completed temporary file."""
    cache = tmp_path / "dump-_owner-repo.json"
    original = b'{"item": "old"}'
    cache.write_bytes(original)
    cache.chmod(mode)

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


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX modes")
def test_new_cache_follows_umask(tmp_path: Path) -> None:
    """A first save gets the usual permissions of a new file, not private ones."""
    previous = os.umask(0o027)
    try:
        cache = Path(save_data({"item": "new"}, str(tmp_path), "owner/repo"))
    finally:
        os.umask(previous)

    assert cache.stat().st_mode & 0o777 == 0o640


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX links")
def test_save_reaches_linked_cache_with_long_name(tmp_path: Path) -> None:
    """The temporary file has its own name, so a cache name near the system limit stays writable."""
    real = tmp_path / f"{'c' * 240}.json"
    real.write_text("{}", encoding="utf-8")
    (tmp_path / "dump-_owner-repo.json").symlink_to(real)

    save_data({"item": "new"}, str(tmp_path), "owner/repo")

    assert "new" in real.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "place",
    [
        pytest.param(shutil.copyfile, id="file"),
        pytest.param(os.symlink, id="link", marks=pytest.mark.skipif(os.name == "nt", reason="needs POSIX links")),
    ],
)
def test_save_leaves_neighbor_of_cache_unchanged(place: Callable[[Path, Path], object], tmp_path: Path) -> None:
    """An update changes only the cache, not another entry of the same folder."""
    other = tmp_path / "other.txt"
    other.write_text("other", encoding="utf-8")
    neighbor = tmp_path / f"dump-_owner-repo.json.{os.getpid()}.tmp"
    place(other, neighbor)

    cache = Path(save_data({"item": "new"}, str(tmp_path), "owner/repo"))

    assert "new" in cache.read_text(encoding="utf-8")
    assert not cache.is_symlink()
    assert neighbor.read_text(encoding="utf-8") == "other"
    assert sorted(tmp_path.iterdir()) == sorted([cache, neighbor, other])


@mock.patch("repo_stats.data_io.secrets.token_hex", autospec=True, return_value="used")
def test_save_keeps_existing_file_with_same_temporary_name(token_hex, tmp_path: Path) -> None:
    """A save writes to a new temporary file only and removes only the one it created."""
    existing = tmp_path / ".used.tmp"
    existing.write_text("other", encoding="utf-8")

    with pytest.raises(FileExistsError):
        save_data({"item": "new"}, str(tmp_path), "owner/repo")

    assert existing.read_text(encoding="utf-8") == "other"
    assert list(tmp_path.iterdir()) == [existing]
