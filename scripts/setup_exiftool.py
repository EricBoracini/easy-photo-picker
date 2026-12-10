"""Download the pinned upstream Windows metadata reader for local/CI builds."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from urllib.request import urlopen
from zipfile import ZipFile
import shutil

URL = "https://oliverbetz.de/cms/files/Artikel/ExifTool-for-Windows/exiftool-13.67_64.zip"
SHA256 = "3255a874bf6f6dfa2fa73918e9d8e3b2e67314ce955793acbd080878eb97b340"
DESTINATION = Path(__file__).resolve().parents[1] / "vendor" / "exiftool"


def main():
    with urlopen(URL, timeout=90) as response:
        data = response.read()
    if sha256(data).hexdigest() != SHA256:
        raise RuntimeError("ExifTool SHA-256 mismatch; nothing was extracted")
    DESTINATION.mkdir(parents=True, exist_ok=True)
    with ZipFile(BytesIO(data)) as archive:
        for entry in archive.infolist():
            relative = PurePosixPath(entry.filename.replace("\\", "/"))
            if relative.is_absolute() or ".." in relative.parts or any(":" in p for p in relative.parts):
                raise RuntimeError("Invalid archive path")
            # Upstream test samples are unnecessary in the distributed application.
            if relative.parts[:2] == ("exiftool_files", "t"):
                continue
            target = DESTINATION.joinpath(*relative.parts)
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
    if not (DESTINATION / "ExifTool.exe").is_file():
        raise RuntimeError("ExifTool executable not found in package")
    print("ExifTool 13.67 downloaded and verified")


if __name__ == "__main__":
    main()
