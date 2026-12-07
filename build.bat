@echo off
rem Builds "Example POS.exe" (one single file) from "FDisplay 8-27-26.py".
rem Run this on Windows (PyInstaller builds for the system it runs on).
rem Needs 64-bit Python for Windows with the "py" launcher. The exe is created in the
rem "dist" folder next to this file. Rebuild after every change to the .py file.
rem The GitHub workflow runs this same file (it sets PY=python), so this is the one build recipe.

cd /d "%~dp0"
if not defined PY set "PY=py"

echo Installing the packages the app and the build need...
%PY% -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto failed

echo Building...
%PY% -m PyInstaller --onefile --noconsole --name "Example POS" ^
  --collect-data escpos ^
  --hidden-import=win32print ^
  --hidden-import=win32ui ^
  --hidden-import=serial ^
  --hidden-import=serial.tools.list_ports ^
  --hidden-import=reportlab ^
  --clean --noconfirm ^
  "FDisplay 8-27-26.py"
if errorlevel 1 goto failed

echo.
echo Done: %~dp0dist\Example POS.exe
if not defined CI pause
exit /b 0

:failed
echo.
echo The build failed. Scroll up for the error.
if not defined CI pause
exit /b 1
