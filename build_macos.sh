#!/usr/bin/env bash
# Build "King Legacy Fish Macro.app" and a .dmg. Must run on macOS.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
VENV=".build/venv"
APP_NAME="King Legacy Fish Macro"
DMG="dist/KingLegacyFishMacro-macOS.dmg"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "error: a macOS .app must be built on macOS (PyInstaller cannot cross-compile)." >&2
  exit 1
fi

if ! "$PYTHON" -c "import tkinter" >/dev/null 2>&1; then
  cat >&2 <<'EOF'
error: this Python has no tkinter (Tk) support.

Install a Tk-enabled Python, for example:
  * brew install python@3.12 python-tk@3.12
  * or the official installer from https://www.python.org/downloads/macos/

then re-run with:  PYTHON=/opt/homebrew/bin/python3.12 ./build_macos.sh
EOF
  exit 1
fi

if [ ! -d "$VENV" ]; then
  "$PYTHON" -m venv "$VENV"
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt -r requirements-build.txt

# Unit tests (pure numpy, no display needed)
python -m unittest discover -s tests -v

./scripts/make_icns.sh

rm -rf build "dist/$APP_NAME.app"
pyinstaller --noconfirm --clean KingLegacyMacro.spec

# Ad-hoc signature: gives the bundle a stable-enough identity for local use.
# Gatekeeper still wants a Developer ID for distribution; see README.
codesign --force --deep --sign - "dist/$APP_NAME.app"

# Simple drag-to-Applications disk image.
rm -f "$DMG"
STAGE="$(mktemp -d)"
cp -R "dist/$APP_NAME.app" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "$APP_NAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"

echo
echo "Built:"
echo "  dist/$APP_NAME.app"
echo "  $DMG"
