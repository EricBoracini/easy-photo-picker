@echo off
cd /d "%~dp0"
if exist "dist\Easy Photo Picker\Easy Photo Picker.exe" (
  start "" "dist\Easy Photo Picker\Easy Photo Picker.exe" %*
  exit /b
)
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "app.py" %*
  exit /b
)
echo Ambiente nao encontrado. Consulte README.md para instalar.
pause
