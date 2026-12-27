#!/bin/sh
# Makes the folder dist/ModShuttle with the app, which needs no Python. Needs: python3-venv, binutils and libxcb-cursor0.
set -eu
cd "$(dirname "$0")"
echo "Building. This takes a few minutes."
rm -rf dist
python3 -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check pyinstaller "pyooz==0.0.8" "zstandard>=0.22" "PySide6_WebEngine>=6.12"
.venv/bin/python -m PyInstaller --log-level ERROR --noconfirm --name ModShuttle \
  --add-data modshuttle/page.html:modshuttle --add-data modshuttle/data:modshuttle/data \
  --hidden-import ooz --hidden-import zstandard --hidden-import PySide6.QtWebEngineWidgets app.py
dist/ModShuttle/ModShuttle --version
echo "Ready: dist/ModShuttle/ModShuttle"
