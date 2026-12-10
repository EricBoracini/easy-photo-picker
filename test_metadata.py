from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import ExifTags, Image
from PIL.TiffImagePlugin import IFDRational

import metadata_reader
from metadata_reader import read_metadata
from test_backend import write_dng


def write_photo(path):
    exif = Image.Exif()
    exif[271] = "Canon"
    exif[272] = "Canon EOS R5"
    exif[274] = 6
    exif[ExifTags.IFD.Exif] = {
        33434: IFDRational(1, 125),
        33437: IFDRational(28, 10),
        34855: 400,
        36867: "2025:05:03 10:30:45",
        42036: "RF50mm F1.8 STM",
    }
    exif[ExifTags.IFD.GPSInfo] = {
        1: "S", 2: (IFDRational(23), IFDRational(33), IFDRational(0)),
        3: "W", 4: (IFDRational(46), IFDRational(38), IFDRational(0)),
    }
    with Image.new("RGB", (64, 48)) as photo:
        photo.save(path, exif=exif.tobytes())


class MetadataTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.jpeg = self.folder / "-fóto_日本.jpg"
        write_photo(self.jpeg)

    def test_jpeg_with_pillow_when_exiftool_is_missing(self):
        with patch.object(metadata_reader, "EXIFTOOL_PATH", self.folder / "missing.exe"):
            result = read_metadata(str(self.jpeg))
        self.assertEqual(list(result), [
            "Resumo", "Arquivo", "Câmera", "Exposição", "Lente", "GPS", "IPTC/XMP", "Todos",
        ])
        self.assertIn(("Nome", self.jpeg.name), result["Arquivo"])
        self.assertIn(("Fonte", "Pillow (leitura parcial de metadados)"), result["Resumo"])
        self.assertIn(("Modelo", "Canon EOS R5"), result["Câmera"])
        self.assertIn(("ISO", "400"), result["Exposição"])
        self.assertIn(("LensModel", "RF50mm F1.8 STM"), [
            (key.split(":")[-1], value) for key, value in result["Todos"]
        ])
        self.assertIn(("GPS:GPSLatitudeRef", "S"), result["Todos"])
        self.assertEqual(result["IPTC/XMP"], [])

    def test_invalid_executable_falls_back(self):
        invalid = self.folder / "invalid.exe"
        invalid.write_bytes(b"invalid executable")
        with patch.object(metadata_reader, "EXIFTOOL_PATH", invalid):
            result = read_metadata(self.jpeg)
        self.assertIn("ExifTool", dict(result["Resumo"])["Aviso"])
        self.assertIn(("Fabricante", "Canon"), result["Câmera"])

    def test_timeout_and_invalid_output_fall_back(self):
        exe = self.folder / "stub.exe"
        exe.touch()
        with patch.object(metadata_reader, "EXIFTOOL_PATH", exe):
            with patch.object(
                metadata_reader.subprocess, "run", side_effect=subprocess.TimeoutExpired([], 20)
            ):
                result = read_metadata(self.jpeg)
            self.assertIn("20 segundos", dict(result["Resumo"])["Aviso"])
            self.assertIn(("Fabricante", "Canon"), result["Câmera"])
            with patch.object(
                metadata_reader.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, b"invalid JSON", b""),
            ):
                result = read_metadata(self.jpeg)
            self.assertIn("saída do ExifTool", dict(result["Resumo"])["Aviso"])
            self.assertIn(("Fabricante", "Canon"), result["Câmera"])

    def test_corrupt_and_missing_files(self):
        broken = self.folder / "broken.jpg"
        broken.write_bytes(b"\xff\xd8\xff\xe1\x00\x20Exif\x00\x00")
        result = read_metadata(broken)
        self.assertIn(("Tamanho", "12 bytes"), result["Arquivo"])
        self.assertIn("Aviso", dict(result["Resumo"]))
        self.assertEqual(result["Câmera"], [])
        missing = read_metadata(self.folder / "missing.jpg")
        self.assertIn("Status", dict(missing["Resumo"]))
        self.assertEqual(missing["Todos"], [])

    def test_command_reads_utf8_stdin_and_preserves_duplicate_tags(self):
        payload = [{
            "SourceFile": str(self.jpeg),
            "IFD0:Make": "Canon",
            "IFD0:Copy1:Make": "Other",
            "IFD1:ThumbnailImage": "(Binary data 321 bytes, use -b option to extract)",
            "XMP-dc:Subject": ["férias", "São Paulo"],
            "XMP-iptcExt:LocationShown": [{"City": "São Paulo"}],
        }]
        exe = self.folder / "stub.exe"
        exe.touch()
        reply = subprocess.CompletedProcess([], 0, json.dumps(payload).encode("utf-8"), b"")
        with (
            patch.object(metadata_reader, "EXIFTOOL_PATH", exe),
            patch.object(metadata_reader.subprocess, "run", return_value=reply) as run,
        ):
            result = read_metadata(self.jpeg)
        run.assert_called_once_with(
            [str(exe), "-config", "", "-j", "-G1:4", "-a", "-s", "-struct",
             "-U", "-charset", "filename=UTF8", "-@", "-"],
            input=(str(self.jpeg) + "\n").encode("utf-8"), capture_output=True,
            timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            shell=False, check=False, env={**os.environ, "LC_ALL": "C"},
        )
        self.assertEqual(dict(result["Todos"]), {
            "ExifTool:SourceFile": str(self.jpeg),
            "IFD0:Make": "Canon",
            "IFD0:Copy1:Make": "Other",
            "IFD1:ThumbnailImage": "Dados binários (321 bytes)",
            "XMP-dc:Subject": '["férias", "São Paulo"]',
            "XMP-iptcExt:LocationShown": '[{"City": "São Paulo"}]',
        })
        self.assertIn(("Palavras-chave", '["férias", "São Paulo"]'), result["IPTC/XMP"])

    @unittest.skipUnless(metadata_reader.EXIFTOOL_PATH.is_file(), "bundled ExifTool unavailable")
    def test_bundled_exiftool_reads_unicode_jpeg_tiff_and_dng(self):
        tiff = self.folder / "fóto.tiff"
        dng = self.folder / "negativo_原稿.dng"
        write_photo(tiff)
        write_dng(dng)
        for path in (self.jpeg, tiff, dng):
            with self.subTest(path=path):
                before = path.read_bytes()
                modified = path.stat().st_mtime_ns
                result = read_metadata(path)
                self.assertIn(("Fonte", "ExifTool"), result["Resumo"], result["Resumo"])
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(path.stat().st_mtime_ns, modified)
                if path == dng:
                    self.assertIn(("IFD0:DNGVersion", "1.4.0.0"), result["Todos"])
                else:
                    self.assertIn(("Modelo", "Canon EOS R5"), result["Câmera"])
                    self.assertIn(("ISO", "400"), result["Exposição"])
                    self.assertIn(("GPS:GPSLatitudeRef", "South"), result["Todos"])


if __name__ == "__main__":
    unittest.main()
