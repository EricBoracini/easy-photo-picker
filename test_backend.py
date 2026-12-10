import io
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageCms

import backend
from backend import Photo, Store, decode_image, image_cache_key, matches, scan_folder


def write_dng(path):
    """Write an uncompressed 80x64 Bayer DNG with orientation 6 and no preview."""
    width, height = 80, 64
    tags = {
        256: (4, [width]),
        257: (4, [height]),
        258: (3, [16]),
        259: (3, [1]),
        262: (3, [32803]),  # CFA
        273: (4, [0]),  # Strip offset, filled in below
        274: (3, [6]),
        277: (3, [1]),
        278: (4, [height]),
        279: (4, [width * height * 2]),
        33421: (3, [2, 2]),  # CFA repeat pattern dimensions
        33422: (1, [0, 1, 1, 2]),  # RGGB
        50706: (1, [1, 4, 0, 0]),  # DNG version
        50707: (1, [1, 1, 0, 0]),  # Backward version
        50717: (4, [4095]),  # White level
    }
    offset = 8 + 2 + 12 * len(tags) + 4
    tags[273] = (4, [offset])
    directory = bytearray()
    for tag, (kind, values) in sorted(tags.items()):
        payload = struct.pack("<" + {1: "B", 3: "H", 4: "I"}[kind] * len(values), *values)
        directory += struct.pack("<HHI", tag, kind, len(values)) + payload.ljust(4, b"\0")
    pixels = [500 + y * 38 + x * 5 for y in range(height) for x in range(width)]
    path.write_bytes(
        struct.pack("<2sHIH", b"II", 42, 8, len(tags)) + directory
        + struct.pack("<I", 0) + struct.pack(f"<{len(pixels)}H", *pixels)
    )


class BackendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def open_store(self):
        store = Store(self.folder / "app-data")
        self.addCleanup(store.close)
        return store

    def test_annotations_persist_with_normalized_paths_and_updates(self):
        path = self.folder / "photo.jpg"
        alias = str(self.folder / "subdir" / ".." / "photo.jpg")
        store = self.open_store()
        self.assertEqual(store.load(path), Photo(str(path)))
        store.save(Photo(alias, "picked", 5, "blue"))
        self.assertEqual(store.load(path), Photo(str(path), "picked", 5, "blue"))
        store.save(Photo(str(path), "rejected", 2, "red"))
        store.close()
        reopened = self.open_store()
        self.assertEqual(reopened.load(alias), Photo(alias, "rejected", 2, "red"))
        self.assertEqual(reopened.load(self.folder / "other" / path.name).rating, 0)

    @unittest.skipUnless(os.name == "nt", "Windows short paths")
    def test_windows_short_path_and_long_path_share_annotations(self):
        import ctypes
        photo = self.folder / "long photo filename.jpg"
        photo.write_bytes(b"fixture")
        get_short = ctypes.windll.kernel32.GetShortPathNameW
        required = get_short(str(photo), None, 0)
        if not required:
            self.skipTest("Short names unavailable")
        buffer = ctypes.create_unicode_buffer(required)
        get_short(str(photo), buffer, required)
        if os.path.normcase(buffer.value) == os.path.normcase(str(photo)):
            self.skipTest("No 8.3 alias on this filesystem")
        store = self.open_store()
        store.save(Photo(buffer.value, "picked", 5, "blue"))
        self.assertEqual(store.load(photo).rating, 5)
        self.assertEqual(store.load(photo).color, "blue")
        store.set_hidden(buffer.value, True)
        self.assertTrue(store.is_hidden(photo))

    def test_exclusions_persist_without_touching_original_or_annotations(self):
        path = self.folder / "photo.jpg"
        path.write_bytes(b"original")
        original_mtime = path.stat().st_mtime_ns
        store = self.open_store()
        photo = Photo(str(path), "picked", 4, "blue")
        store.save(photo)
        self.assertFalse(store.is_hidden(path))
        store.set_hidden(path, True)
        store.set_hidden(path, True)
        store.close()

        reopened = self.open_store()
        self.assertTrue(reopened.is_hidden(self.folder / "sub" / ".." / path.name))
        self.assertEqual(scan_folder(self.folder), [str(path)])
        self.assertEqual([p for p in scan_folder(self.folder) if not reopened.is_hidden(p)], [])
        self.assertEqual(reopened.load(path), photo)
        reopened.set_hidden(path, False)
        reopened.close()

        visible = self.open_store()
        self.assertFalse(visible.is_hidden(path))
        self.assertEqual(visible.load(path), photo)
        self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual(path.stat().st_mtime_ns, original_mtime)

    def test_combined_filters(self):
        photos = [
            Photo("a", "picked", 5, "blue"),
            Photo("b", "picked", 4, "red"),
            Photo("c", "rejected", 5, "blue"),
            Photo("d", "picked", 3, "blue"),
            Photo("e", "picked", 5, "green"),
            Photo("f"),
        ]
        self.assertEqual(
            [p.path for p in photos if matches(p, "picked", 4, True, {"blue", "red"})],
            ["a", "b"],
        )
        self.assertEqual([p.path for p in photos if matches(p, stars=4, minimum=False)], ["b"])
        self.assertEqual([p.path for p in photos if matches(p, "none", 0, colors={"none"})], ["f"])
        self.assertEqual([p.path for p in photos if matches(p, stars=0)], ["f"])
        self.assertTrue(all(matches(p, colors=set()) for p in photos))

    def test_scan_is_nonrecursive_case_insensitive_and_natural(self):
        expected = ["IMG2.JPG", "img9.DNG", "img10.heic", "img21.tiff"]
        for name in [*reversed(expected), "img1.txt", "img3.jpg.bak"]:
            (self.folder / name).touch()
        nested = self.folder / "img0.jpg"
        nested.mkdir()
        (nested / "nested.png").touch()
        self.assertEqual(scan_folder(self.folder), [str(self.folder / p) for p in expected])

    def test_orients_jpeg_tiff_and_heic_once_before_resizing(self):
        image = Image.new("RGB", (64, 32), "red")
        image.paste("blue", (32, 0, 64, 32))
        exif = image.getexif()
        exif[274] = 6
        cases = [("jpg", exif), ("tiff", exif), ("heic", exif), ("heic", exif.tobytes())]
        for suffix, metadata in cases:
            with self.subTest(suffix=suffix, metadata=type(metadata).__name__):
                path = self.folder / f"oriented.{suffix}"
                image.save(path, exif=metadata)
                decoded, label = decode_image(path, max_size=24)
                self.assertTrue(label)
                self.assertEqual(decoded.size, (12, 24))
                top, bottom = decoded.getpixel((6, 3)), decoded.getpixel((6, 20))
                self.assertGreater(top[0], top[2])
                self.assertGreater(bottom[2], bottom[0])

    def test_remaining_raster_formats_and_transparent_icc_image(self):
        for suffix in ("png", "webp", "bmp"):
            with self.subTest(suffix=suffix):
                path = self.folder / f"raster.{suffix}"
                Image.new("RGB", (18, 12), "green").save(path)
                self.assertEqual(decode_image(path)[0].size, (18, 12))
        path = self.folder / "alpha.png"
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        Image.new("RGBA", (3, 5), (30, 60, 150, 90)).save(path, icc_profile=icc)
        decoded, _ = decode_image(path)
        self.assertEqual(decoded.getpixel((0, 0)), (30, 60, 150, 90))
        self.assertIn("sRGB", ImageCms.getProfileName(io.BytesIO(decoded.info["icc_profile"])))

    def test_corruption_reports_the_file(self):
        for name in ("broken.jpg", "broken.dng", "broken.heic"):
            with self.subTest(name=name):
                path = self.folder / name
                path.write_bytes(b"not an image")
                with self.assertRaisesRegex(OSError, name.replace(".", r"\.")):
                    decode_image(path)

    def test_raw_fallback_decodes_synthetic_dng_with_camera_orientation(self):
        path = self.folder / "bayer Δ.dng"
        write_dng(path)
        image, label = decode_image(path)
        self.assertEqual(label, "RAW decoded")
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.size, (64, 80))
        self.assertNotEqual(image.getpixel((8, 40)), image.getpixel((54, 40)))

    def test_raw_preview_uses_exif_or_camera_orientation_once(self):
        path = self.folder / "preview.dng"
        path.touch()
        preview = Image.new("RGB", (40, 24), "red")
        preview.paste("blue", (20, 0, 40, 24))
        for orientation, expected_size in [(None, (24, 40)), (6, (24, 40)), (1, (40, 24))]:
            with self.subTest(orientation=orientation):
                exif = Image.Exif()
                if orientation is not None:
                    exif[274] = orientation
                stream = io.BytesIO()
                preview.save(stream, format="JPEG", exif=exif)
                raw = MagicMock()
                raw.sizes.flip = 6
                raw.extract_thumb.return_value = SimpleNamespace(
                    format=backend.rawpy.ThumbFormat.JPEG, data=stream.getvalue()
                )
                with patch.object(backend.rawpy, "imread") as imread:
                    imread.return_value.__enter__.return_value = raw
                    decoded, label = decode_image(path)
                self.assertEqual(label, "RAW embedded preview")
                self.assertEqual(decoded.size, expected_size)
                self.assertGreater(decoded.getpixel((5, 5))[0], 200)
                self.assertGreater(decoded.getpixel((decoded.width - 5, decoded.height - 5))[2], 200)
                raw.postprocess.assert_not_called()

    def test_cache_key_changes_with_size_and_source_updates(self):
        path = self.folder / "photo.jpg"
        path.write_bytes(b"original")
        original = image_cache_key(path, 128)
        self.assertEqual(original, image_cache_key(self.folder / "sub" / ".." / path.name, 128)
                         if os.name == "nt" else image_cache_key(path, 128))
        self.assertNotEqual(original, image_cache_key(path, 256))
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        self.assertNotEqual(original, image_cache_key(path, 128))


if __name__ == "__main__":
    unittest.main()
