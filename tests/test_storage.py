from __future__ import annotations

import errno

from imgdrop import storage


def test_atomic_move_falls_back_across_filesystems(tmp_path, monkeypatch):
    source = tmp_path / "source.tmp"
    destination = tmp_path / "nested" / "image.webp"
    source.write_bytes(b"image data")

    real_replace = storage.os.replace
    calls = 0

    def replace_with_cross_device_error(old, new):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(old, new)

    monkeypatch.setattr(storage.os, "replace", replace_with_cross_device_error)

    storage.atomic_move(source, destination)

    assert destination.read_bytes() == b"image data"
    assert not source.exists()
    assert not list(destination.parent.glob(".*.tmp"))
