# Third-party software

Easy Photo Picker uses PySide6/Qt, Pillow, rawpy/LibRaw, pillow-heif/libheif, NumPy, pywin32 and ExifTool with its Windows Perl runtime. Those projects retain their respective copyrights and licenses.

Python dependencies are pinned in `requirements.txt`. Their upstream license notices are provided by the installed distributions. PyInstaller creates the Windows distribution under its bootloader exception. PySide6/Qt includes LGPL-licensed components; its shared libraries remain separate in the application distribution.

ExifTool 13.67 Windows package: https://oliverbetz.de/pages/Artikel/ExifTool-for-Windows

ExifTool source and terms: https://github.com/exiftool/exiftool and https://exiftool.org/

The downloaded package retains the upstream LICENSE and Strawberry Perl license archive. `scripts/setup_exiftool.py` verifies the pinned package digest. No third-party source or executable is relicensed by this repository.
