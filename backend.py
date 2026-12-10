"""Photo discovery, local annotations, and display-image decoding."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import sqlite3

from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener
import rawpy


RAW_EXTENSIONS = {
    ".arw", ".cr2", ".cr3", ".dng", ".nef", ".nrw", ".orf", ".pef",
    ".raf", ".raw", ".rw2", ".srw",
}
SUPPORTED_EXTENSIONS = RAW_EXTENSIONS | {
    ".bmp", ".heic", ".heif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp",
}

register_heif_opener()


@dataclass
class Photo:
    path: str
    flag: str = "none"
    rating: int = 0
    color: str = "none"


def _path_key(path: str | Path) -> str:
    # Windows may report one file through both its 8.3 and long pathname.
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


class Store:
    """Persist annotations and visibility independently in a local SQLite file."""

    def __init__(self, data_dir: Path):
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(data_dir / "annotations.sqlite3")
        try:
            with self._db:
                self._db.executescript("""
                    CREATE TABLE IF NOT EXISTS annotations (
                        path TEXT PRIMARY KEY,
                        flag TEXT NOT NULL,
                        rating INTEGER NOT NULL,
                        color TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS hidden_photos (
                        path TEXT PRIMARY KEY
                    );
                """)
        except sqlite3.Error:
            self._db.close()
            raise

    def load(self, path: str | Path) -> Photo:
        row = self._db.execute(
            "SELECT flag, rating, color FROM annotations WHERE path = ?",
            (_path_key(path),),
        ).fetchone()
        return Photo(os.fspath(path), *row) if row is not None else Photo(os.fspath(path))

    def save(self, photo: Photo) -> None:
        with self._db:
            self._db.execute("""
                INSERT INTO annotations (path, flag, rating, color)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    flag = excluded.flag, rating = excluded.rating, color = excluded.color
            """, (_path_key(photo.path), photo.flag, photo.rating, photo.color))

    def set_hidden(self, path: str | Path, hidden: bool) -> None:
        with self._db:
            if hidden:
                self._db.execute(
                    "INSERT OR IGNORE INTO hidden_photos (path) VALUES (?)",
                    (_path_key(path),),
                )
            else:
                self._db.execute("DELETE FROM hidden_photos WHERE path = ?", (_path_key(path),))

    def is_hidden(self, path: str | Path) -> bool:
        return self._db.execute(
            "SELECT 1 FROM hidden_photos WHERE path = ?", (_path_key(path),)
        ).fetchone() is not None

    def close(self) -> None:
        self._db.close()


def _natural_key(path: Path) -> tuple:
    parts = re.split(r"([0-9]+)", path.name.casefold())
    return tuple(int(part) if index % 2 else part for index, part in enumerate(parts)), path.name


def scan_folder(folder: str | Path) -> list[str]:
    """Return naturally ordered absolute paths to supported direct files."""
    files = (
        path for path in Path(os.path.abspath(folder)).iterdir()
        if path.suffix.lower() in SUPPORTED_EXTENSIONS and path.is_file()
    )
    return [str(path) for path in sorted(files, key=_natural_key)]


def matches(
    photo: Photo, flag: str = "all", stars: int = -1,
    minimum: bool = True, colors: set[str] | None = None,
) -> bool:
    """Match all active criteria. Zero stars selects unrated photos."""
    if flag != "all" and photo.flag != flag:
        return False
    if stars >= 0:
        if minimum and stars > 0:
            if photo.rating < stars:
                return False
        elif photo.rating != stars:
            return False
    return not colors or photo.color in colors


def image_cache_key(path: str | Path, max_size: int = 2000) -> str:
    """Key for caller-managed disk caches, versioned by source and display size."""
    stat = os.stat(os.path.abspath(path))
    fingerprint = (1, _path_key(path), stat.st_size, stat.st_mtime_ns, max_size)
    return sha256(repr(fingerprint).encode("utf-8", errors="surrogatepass")).hexdigest()


def _display_image(image: Image.Image) -> Image.Image:
    # Some formats, including TIFF, handle orientation in their pixel loader.
    heif_orientation = None
    if image.format == "HEIF" and image.info.get("original_orientation"):
        # pillow-heif resets EXIF even when the container has no rotation.
        # Inspect container transformations before the Pillow plugin loads pixels.
        frames = getattr(image, "_heif_file", None)
        if frames is not None:
            handle = getattr(frames[image.tell()], "_c_image", None)
            transforms = getattr(handle, "transformations", None)
            if transforms is not None and not any(t[0] in {"irot", "imir"} for t in transforms):
                heif_orientation = image.info["original_orientation"]
    image.load()
    if heif_orientation is not None:
        image.getexif()[274] = heif_orientation
    image = ImageOps.exif_transpose(image)
    alpha = image.convert("RGBA").getchannel("A") if image.has_transparency_data else None
    profile = image.info.get("icc_profile")
    rgb = None
    if profile:
        source = image
        if source.mode == "LA":
            source = source.getchannel("L")
        elif source.mode not in {"RGB", "L", "CMYK", "LAB"}:
            source = source.convert("RGB")
        try:
            rgb = ImageCms.profileToProfile(
                source, BytesIO(profile), ImageCms.createProfile("sRGB"), outputMode="RGB"
            )
        except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
            pass
    if rgb is None:
        rgb = image.convert("RGB")
        rgb.info.pop("icc_profile", None)
    if alpha is not None:
        rgb.putalpha(alpha)
    return rgb


# LibRaw flip flags encode horizontal/vertical flips and transposition.
_RAW_TRANSPOSE = {
    1: Image.Transpose.FLIP_LEFT_RIGHT,
    2: Image.Transpose.FLIP_TOP_BOTTOM,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.TRANSPOSE,
    5: Image.Transpose.ROTATE_90,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
}


def _raw_preview(raw: rawpy.RawPy) -> Image.Image | None:
    try:
        thumb = raw.extract_thumb()
        if thumb.format == rawpy.ThumbFormat.JPEG:
            with Image.open(BytesIO(thumb.data)) as preview:
                orientation = preview.getexif().get(274)
                image = _display_image(preview)
        elif thumb.format == rawpy.ThumbFormat.BITMAP:
            orientation = None
            image = _display_image(Image.fromarray(thumb.data))
        else:
            return None
    except (rawpy.LibRawError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        return None

    if orientation not in range(1, 9):
        transform = _RAW_TRANSPOSE.get(raw.sizes.flip)
        if transform is not None:
            image = image.transpose(transform)
    return image


def decode_image(path: str | Path, max_size: int = 2000) -> tuple[Image.Image, str]:
    """Decode a bounded RGB/RGBA image and return its display label.

    Unreadable images raise OSError. The image owns its loaded pixel data.
    """
    if max_size < 1:
        raise ValueError("max_size must be positive")

    extension = Path(path).suffix.lower()
    try:
        if extension in RAW_EXTENSIONS:
            # A binary stream also supports paths outside the Windows ANSI code page.
            with open(path, "rb") as source, rawpy.imread(source) as raw:
                image = _raw_preview(raw)
                if image is None:
                    image = Image.fromarray(raw.postprocess(use_camera_wb=True))
                    label = "RAW decoded"
                else:
                    label = "RAW embedded preview"
        else:
            with Image.open(path) as source:
                label = source.format or extension.lstrip(".").upper()
                if source.format == "JPEG":
                    source.draft("RGB", (max_size, max_size))
                image = _display_image(source)
        image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        return image, label
    except (rawpy.LibRawError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise OSError(f"Cannot decode image {os.fspath(path)!r}: {exc}") from exc
