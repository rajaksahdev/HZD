"""Report photos (Stage 19): checked, shrunk and re-encoded so no metadata survives.

- At most 5 MB uploaded, and only JPEG, PNG or WebP, judged by the file's own bytes, not by its
  name or the type the browser claims.
- At most 40 megapixels (a "decompression bomb" is refused before it is decoded).
- Turned upright from its EXIF orientation, then re-encoded as a fresh JPEG of at most 1600 px.
  Writing a new file from the pixels drops every metadata block (EXIF with GPS position,
  camera serial and time, XMP, IPTC, ICC), so a photo never gives away where its sender
  lives. Tests check the output has no EXIF at all.
- Stored as data/reports/photos/<sha256>.jpg, named by its content.
"""

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from api.config import settings

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_SIDE = 1600
FOLDER = settings.data_dir / "reports" / "photos"
MAGIC = {
    b"\xff\xd8\xff": "JPEG",
    b"\x89PNG\r\n\x1a\n": "PNG",
}  # WebP: "RIFF" .... "WEBP"


class BadPhoto(ValueError):
    """A photo that is refused; the message says why."""


@dataclass
class Photo:
    name: str  # file name it is stored under
    width: int
    height: int
    bytes_in: int
    bytes_out: int


def sniff(data: bytes) -> str | None:
    for magic, kind in MAGIC.items():
        if data.startswith(magic):
            return kind
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def clean(data: bytes) -> tuple[bytes, int, int]:
    """The photo as a new JPEG with no metadata, upright, at most MAX_SIDE pixels."""
    if len(data) > MAX_BYTES:
        raise BadPhoto(f"photos up to {MAX_BYTES // (1024 * 1024)} MB")
    kind = sniff(data)
    if kind is None:
        raise BadPhoto("a JPEG, PNG or WebP photo")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format != kind:
                raise BadPhoto("a photo whose contents match its type")
            if probe.width * probe.height > MAX_PIXELS:
                raise BadPhoto(f"photos up to {MAX_PIXELS // 1_000_000} megapixels")
            probe.verify()  # structure check; the image must be reopened after this
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            upright = ImageOps.exif_transpose(image)
            pixels = upright.convert("RGB")  # drops alpha and palette; JPEG has neither
    except BadPhoto:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
    ) as exc:
        raise BadPhoto(f"a photo that opens cleanly ({type(exc).__name__})") from exc
    pixels.thumbnail((MAX_SIDE, MAX_SIDE))
    clean_pixels = Image.new("RGB", pixels.size)
    clean_pixels.paste(pixels)  # a new image: nothing carried over but the pixels
    out = io.BytesIO()
    clean_pixels.save(out, "JPEG", quality=85, optimize=True)
    return out.getvalue(), clean_pixels.width, clean_pixels.height


def store(data: bytes, folder: Path | None = None) -> Photo:
    cleaned, width, height = clean(data)
    folder = folder or FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(cleaned).hexdigest()[:32] + ".jpg"
    path = folder / name
    if not path.exists():
        path.write_bytes(cleaned)
    return Photo(name, width, height, len(data), len(cleaned))
