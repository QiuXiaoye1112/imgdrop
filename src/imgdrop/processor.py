from __future__ import annotations

import io
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from . import config
from .storage import valid_magic


LOGGER = logging.getLogger("imgdrop.processor")
Image.MAX_IMAGE_PIXELS = config.MAX_PIXELS


@dataclass
class ProcessedImage:
    path: Path
    extension: str
    mime_type: str
    size_bytes: int
    width: int
    height: int
    sha256: str


def _watermark_text(settings: dict, username: str, public_base_url: str) -> str:
    parts = []
    text = str(settings.get("watermark_text") or "").strip()
    if text:
        parts.append(text)
    if settings.get("watermark_site_enabled"):
        parts.append(public_base_url)
    if settings.get("watermark_username_enabled"):
        parts.append(username)
    return " · ".join(parts)


def _draw_watermark(image: Image.Image, text: str) -> Image.Image:
    if not text:
        return image
    base = image.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", max(12, min(28, base.width // 45)))
    except OSError:
        font = ImageFont.load_default()
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    padding = max(8, base.width // 120)
    x = max(padding, base.width - (right - left) - padding * 2)
    y = max(padding, base.height - (bottom - top) - padding * 2)
    draw.rounded_rectangle(
        (x - padding, y - padding, base.width - padding, base.height - padding),
        radius=padding // 2,
        fill=(0, 0, 0, 110),
    )
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 190))
    return Image.alpha_composite(base, overlay)


def _save_image(image: Image.Image, destination: Path, extension: str, source: Image.Image, strip_metadata: bool, quality: int) -> None:
    format_name = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[extension]
    output = image
    options: dict = {}
    if format_name == "JPEG":
        if output.mode not in {"RGB", "L"}:
            output = output.convert("RGB")
        options.update(quality=quality, optimize=True)
    elif format_name == "WEBP":
        if output.mode == "CMYK":
            output = output.convert("RGB")
        options.update(quality=quality, method=6)
    elif format_name == "PNG":
        options.update(optimize=True)
    if not strip_metadata:
        exif = source.getexif()
        # Pixels are normalized below, so retaining Orientation would make
        # clients rotate the already-corrected image a second time.
        exif.pop(274, None)
        if exif and format_name in {"JPEG", "WEBP"}:
            options["exif"] = exif.tobytes()
    output.save(destination, format=format_name, **options)


def _preserve_original(source: Path, destination: Path, extension: str) -> ProcessedImage:
    width = height = 0
    try:
        with Image.open(source) as opened:
            width, height = opened.size
    except (UnidentifiedImageError, OSError):
        # AVIF decoding is optional in Pillow builds; validated bytes are
        # still safe to preserve when dimensions cannot be decoded.
        pass
    shutil.copyfile(source, destination)
    return ProcessedImage(
        destination,
        extension,
        config.ALLOWED_MIME[extension],
        destination.stat().st_size,
        width,
        height,
        "",
    )


def process(source: Path, original_extension: str, destination: Path, settings: dict, username: str, public_base_url: str) -> ProcessedImage:
    extension = original_extension.lower()
    if extension not in config.ALLOWED_EXTENSIONS:
        raise ValueError("不是允许的图片格式")
    with source.open("rb") as stream:
        header = stream.read(128)
    if not valid_magic(extension, header):
        raise ValueError("图片文件内容与扩展名不匹配")

    # Animated GIF and AVIF are intentionally byte-preserved. Pillow builds differ
    # in AVIF support; preserving the validated original keeps those public URLs stable.
    if extension in {".gif", ".avif"}:
        return _preserve_original(source, destination, extension)

    try:
        with Image.open(source) as opened:
            width, height = opened.size
            if width <= 0 or height <= 0 or width * height > config.MAX_PIXELS:
                raise ValueError("图片尺寸超过服务器限制")
            opened.load()
            if bool(getattr(opened, "is_animated", False)):
                # Do not re-encode animated WebP/APNG until frame-preserving
                # processing is available; otherwise frames would be lost.
                return _preserve_original(source, destination, extension)
            image = ImageOps.exif_transpose(opened)
            width, height = image.size
            convert = bool(settings.get("convert_webp")) and extension in {".jpg", ".jpeg", ".png"}
            output_extension = ".webp" if convert else extension
            watermark = bool(settings.get("watermark_enabled"))
            text = _watermark_text(settings, username, public_base_url)
            if watermark and text:
                image = _draw_watermark(image, text)
            _save_image(
                image,
                destination,
                output_extension,
                opened,
                bool(settings.get("strip_metadata", True)),
                int(settings.get("webp_quality", 85)),
            )
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("图片内容无法读取") from exc
    except Image.DecompressionBombError as exc:
        raise ValueError("图片尺寸超过服务器限制") from exc

    with destination.open("rb") as stream:
        import hashlib

        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        sha256 = digest.hexdigest()
    return ProcessedImage(destination, output_extension, config.ALLOWED_MIME[output_extension], destination.stat().st_size, width, height, sha256)
