"""Tests for ImageStorage."""

from __future__ import annotations

import pytest

from imagen.services.storage import ImageStorage


def test_make_relative_path_format(tmp_path) -> None:
    """Path should be YYYY/MM/DD/{hash12}.{suffix}."""
    rel = ImageStorage.make_relative_path(user_id=1, prompt="a cat")
    parts = rel.split("/")
    assert len(parts) == 4
    assert len(parts[0]) == 4 and parts[0].isdigit()  # YYYY
    assert len(parts[1]) == 2 and parts[1].isdigit()  # MM
    assert len(parts[2]) == 2 and parts[2].isdigit()  # DD
    filename = parts[3]
    assert filename.endswith(".png")
    assert len(filename.split(".")[0]) == 12  # hash12


def test_make_relative_path_unique(tmp_path) -> None:
    """Two calls with same prompt get different paths (timestamp varies)."""
    import time
    a = ImageStorage.make_relative_path(user_id=1, prompt="a cat")
    time.sleep(0.01)  # ensure different timestamp_ns
    b = ImageStorage.make_relative_path(user_id=1, prompt="a cat")
    assert a != b


def test_make_relative_path_custom_suffix(tmp_path) -> None:
    rel = ImageStorage.make_relative_path(user_id=1, prompt="x", suffix=".jpg")
    assert rel.endswith(".jpg")


def test_storage_creates_output_dir(tmp_path) -> None:
    out = tmp_path / "images"
    assert not out.exists()
    ImageStorage(out)
    assert out.exists()
    assert out.is_dir()


def test_save_bytes(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    rel = "2026/06/14/abc.png"
    abs_path, size = storage.save_bytes(b"hello world", rel)
    assert abs_path.exists()
    assert size == 11
    assert abs_path.read_bytes() == b"hello world"


def test_save_bytes_creates_parent_dirs(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    rel = "2026/06/14/abc.png"
    abs_path, _ = storage.save_bytes(b"x", rel)
    assert abs_path.parent.exists()


def test_get_absolute_path_inside_output(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    abs_path = storage.get_absolute_path("2026/06/x.png")
    assert abs_path == (tmp_path / "out" / "2026" / "06" / "x.png").resolve()


def test_get_absolute_path_traversal_rejected(tmp_path) -> None:
    """Path traversal attempts should raise."""
    storage = ImageStorage(tmp_path / "out")
    with pytest.raises(ValueError, match="Path traversal"):
        storage.get_absolute_path("../../../etc/passwd")
    with pytest.raises(ValueError, match="Path traversal"):
        storage.get_absolute_path("/etc/passwd")


def test_delete_existing(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    rel = "2026/06/x.png"
    storage.save_bytes(b"x", rel)
    assert storage.delete(rel) is True
    assert not storage.exists(rel)


def test_delete_nonexistent(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    assert storage.delete("nope.png") is False


def test_exists(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    assert storage.exists("nope.png") is False
    storage.save_bytes(b"x", "2026/06/yes.png")
    assert storage.exists("2026/06/yes.png") is True


def test_file_size(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    assert storage.file_size("nope.png") == 0
    storage.save_bytes(b"12345", "x.png")
    assert storage.file_size("x.png") == 5


def test_total_size_and_count(tmp_path) -> None:
    storage = ImageStorage(tmp_path / "out")
    assert storage.total_size() == 0
    assert storage.count_files() == 0
    storage.save_bytes(b"123", "a.png")
    storage.save_bytes(b"4567", "b.png")
    assert storage.total_size() == 7
    assert storage.count_files() == 2
