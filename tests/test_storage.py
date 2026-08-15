from __future__ import annotations

import errno

from PIL import Image

from imgdrop import storage
from imgdrop.processor import process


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


def test_animated_webp_is_preserved_without_losing_frames(tmp_path):
    source = tmp_path / "animated.webp"
    destination = tmp_path / "processed.webp"
    first = Image.new("RGBA", (12, 9), "red")
    second = Image.new("RGBA", (12, 9), "blue")
    first.save(source, format="WEBP", save_all=True, append_images=[second], duration=80, loop=0)

    result = process(
        source,
        ".webp",
        destination,
        {"convert_webp": True, "webp_quality": 85, "strip_metadata": True, "watermark_enabled": True},
        "tester",
        "https://images.example.test",
    )

    assert result.extension == ".webp"
    with Image.open(destination) as output:
        assert output.is_animated
        assert output.n_frames == 2
        assert output.size == (12, 9)


def test_exif_orientation_is_applied_and_removed(tmp_path):
    source = tmp_path / "oriented.jpg"
    destination = tmp_path / "processed.jpg"
    image = Image.new("RGB", (10, 20), "green")
    exif = image.getexif()
    exif[274] = 6
    image.save(source, format="JPEG", exif=exif.tobytes())

    result = process(
        source,
        ".jpg",
        destination,
        {"convert_webp": False, "webp_quality": 85, "strip_metadata": False, "watermark_enabled": False},
        "tester",
        "https://images.example.test",
    )

    assert result.width == 20
    assert result.height == 10
    with Image.open(destination) as output:
        assert output.size == (20, 10)
        assert output.getexif().get(274) is None
