@echo off
rem Makes the folder dist\ModShuttle with ModShuttle.exe, which needs no Python. Needs: Python 3.10 or newer from python.org.
cd /d "%~dp0"
echo Building. This takes a few minutes.
if exist dist rmdir /s /q dist
py -3 -m venv .venv 2>nul || python -m venv .venv || goto :failed
.venv\Scripts\python -m pip install --quiet --disable-pip-version-check pyinstaller "pyooz==0.0.8" "zstandard>=0.22" "PySide6_WebEngine>=6.12" || goto :failed
.venv\Scripts\python -m PyInstaller --log-level ERROR --noconfirm --windowed --icon modshuttle\data\icon.ico --name ModShuttle --add-data modshuttle\page.html;modshuttle --add-data modshuttle\data;modshuttle\data --hidden-import ooz --hidden-import zstandard --hidden-import PySide6.QtWebEngineWidgets app.py || goto :failed
start /wait "" dist\ModShuttle\ModShuttle.exe --version || goto :failed
echo Ready: dist\ModShuttle\ModShuttle.exe
pause
exit /b 0
:failed
echo It stopped. The lines above say why.
pause
exit /b 1
