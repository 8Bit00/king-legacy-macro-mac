#!/usr/bin/env bash
# Build assets/icon.icns from assets/icon.png (macOS only: needs sips + iconutil).
set -euo pipefail
cd "$(dirname "$0")/.."

SRC="assets/icon.png"
OUT="assets/icon.icns"
SET=".build/icon.iconset"

[ -f "$SRC" ] || { echo "missing $SRC"; exit 1; }

rm -rf "$SET"
mkdir -p "$SET"

# Apple's required iconset names: size and @2x variants.
for spec in "16 icon_16x16" "32 icon_16x16@2x" "32 icon_32x32" "64 icon_32x32@2x" \
            "128 icon_128x128" "256 icon_128x128@2x" "256 icon_256x256" \
            "512 icon_256x256@2x" "512 icon_512x512" "1024 icon_512x512@2x"; do
  read -r size name <<< "$spec"
  sips -z "$size" "$size" "$SRC" --out "$SET/$name.png" >/dev/null
done

iconutil -c icns "$SET" -o "$OUT"
echo "wrote $OUT"
