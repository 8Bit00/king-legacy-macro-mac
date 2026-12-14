# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the macOS .app bundle.

Build with:  pyinstaller --noconfirm --clean KingLegacyMacro.spec
or just run ./build_macos.sh
"""

import sys

APP_NAME = "King Legacy Fish Macro"
BUNDLE_ID = "com.asphaltcake.kinglegacyfishmacro"

# Pick the right pynput backend for the host that is doing the build.
_backend = {"darwin": "darwin", "win32": "win32"}.get(sys.platform, "xorg")
hiddenimports = [
    f"pynput.keyboard._{_backend}",
    f"pynput.mouse._{_backend}",
    "PIL._tkinter_finder",
]

a = Analysis(
    ["src/king_legacy_macro.py"],
    pathex=["src"],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "unittest", "pydoc"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=APP_NAME,
)

app = BUNDLE(
    coll,
    name=f"{APP_NAME}.app",
    icon="assets/icon.icns",
    bundle_identifier=BUNDLE_ID,
    info_plist={
        "CFBundleDisplayName": APP_NAME,
        "CFBundleShortVersionString": "1.0.9",
        "CFBundleVersion": "10",
        "LSMinimumSystemVersion": "11.0",
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "NSScreenCaptureUsageDescription": (
            "Reads the pixels of the fishing bar to know when to click."
        ),
        "NSHumanReadableCopyright": (
            "Macro by AsphaltCake. macOS port built with PyInstaller."
        ),
    },
)
