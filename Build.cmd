@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --windowed --onedir --name "Easy Photo Picker" --icon assets\icon.ico --add-data "assets;assets" --add-data "vendor/exiftool;vendor/exiftool" --collect-all rawpy --collect-all pillow_heif --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets --exclude-module PySide6.QtPdf --exclude-module PySide6.QtPdfWidgets app.py
