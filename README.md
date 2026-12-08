# King Legacy Fish Macro — macOS port

Native macOS rebuild of AsphaltCake's Windows `King Legacy Fish Macro.exe`
(PyInstaller/Python app), packaged as a standard **`.app` bundle** plus a
drag-to-Applications **`.dmg`**.

> **AppImage is Linux-only.** The macOS equivalent is an `.app` inside a
> `.dmg`, which is what this project builds. (A Linux AppImage could be added
> with a second spec; the input layer would need an X11/Wayland backend.)

Original macro by **AsphaltCake** — <https://www.youtube.com/@AsphaltCake>.
This port keeps the original UI, settings file format and pixel-detection
logic. Credit the original author if you share or modify it (as the in-app
terms ask).

---

## What changed vs. the `.exe`

The original was Python 3.14 bundled with PyInstaller. It was unpacked and its
bytecode decompiled back to source, then every Windows-only piece was replaced:

| Windows original | macOS port |
| --- | --- |
| `win32api.mouse_event` for click/hold | `pynput.mouse.Controller` (Quartz events) |
| `keyboard` package for global hotkeys | `pynput.keyboard.Listener` (no root needed) |
| `win32gui` window enumeration/focus | removed; browser focus is not hijacked |
| `ctypes.windll.shcore` DPI calls | guarded to Windows only |
| `ctypes.windll` imports | gone |
| Settings next to the `.exe` | `~/Library/Application Support/KingLegacyFishMacro/` |
| `ImageGrab.grab()` overlay | `mss` full-screen grab, resized for Retina |
| Silent first-launch YouTube auto-subscribe | **opt-in** via `KLFM_AUTO_SUBSCRIBE=1` |

Other fixes made during the port:

* The decompiler mangled `get_corner_at_position`; the tuple unpacking is
  restored so corner resize works again.
* The pixel scan is vectorised with numpy (same results, much faster).
* The detection status line is rate-limited instead of printed every frame.
* Screen-capture/hotkey failures surface a dialog instead of dying silently.
* Logs go to `~/Library/Logs/KingLegacyFishMacro.log`.
* A **Setup…** button opens the macOS permission panes you need.

## Why the auto-subscribe is off by default

On first launch the Windows build opened the author's YouTube page and blindly
injected `Tab`, `Tab`, `Enter`, then `Ctrl+W`. That subscribes the user without
consent and types into whatever window has focus. The code is preserved but
only runs if you explicitly set:

```sh
KLFM_AUTO_SUBSCRIBE=1 open "dist/King Legacy Fish Macro.app"
```

## Build

Requires **macOS 11+** and Xcode Command Line Tools (`xcode-select --install`).

```sh
./build_macos.sh
```

This creates a virtualenv in `.build/`, installs dependencies, runs the unit
tests, generates `assets/icon.icns`, builds with PyInstaller, ad-hoc signs the
bundle, and produces:

```
dist/King Legacy Fish Macro.app
dist/KingLegacyFishMacro-macOS.dmg
```

PyInstaller cannot cross-compile, so the `.app` **must** be built on macOS.
`.github/workflows/build-macos.yml` builds arm64 and x86_64 artifacts on GitHub
Actions if you push this folder to a repository.

Run from source while developing:

```sh
python3 -m pip install -r requirements.txt
./run_dev.sh
```

## First run: permissions

macOS blocks synthetic input and screen reading until you allow it. Open
**System Settings → Privacy & Security** and enable the app for:

* **Accessibility** — hotkeys and mouse clicks
* **Input Monitoring** — seeing F1/F2/F3
* **Screen Recording** — reading the fish-bar pixels

Quit and reopen the macro after changing permissions. The in-app **Setup…**
button opens the Accessibility pane and repeats these steps.

Because the bundle is ad-hoc signed (not notarized), Gatekeeper will complain
on first open. Either right-click the app → **Open**, or clear the quarantine
flag:

```sh
xattr -dr com.apple.quarantine "/Applications/King Legacy Fish Macro.app"
```

Ad-hoc signatures change identity when rebuilt, so macOS may ask for the
permissions again after each rebuild.

## Usage

1. In King Legacy, open **Settings** and turn **camera shake off** (or
   detection breaks).
2. Stand in front of water and aim the camera at the fishing bar.
3. Press **F2** (Change Area). Drag the box so:
   * the left edge cuts the middle of the bar on the left,
   * the right edge cuts it just right of the middle,
   * the **top edge just touches the white line** — this is the critical part.
4. Press **Enter** to save, then **F1** to start/stop, **F3** to quit.

Rebinding works in this port; hotkeys are saved to the settings file.

## Updates

The app checks GitHub Releases a few seconds after launch (and via the
**Updates** button). When a newer build exists it downloads the matching
arm64/x86_64 zip, **verifies the published SHA-256**, replaces the bundle in
place and relaunches. If the app cannot write to its folder it falls back to
revealing the downloaded app so you can drag it to Applications.

Because the bundle is ad-hoc signed (not notarized), macOS may ask you to
re-grant permissions after an update — the app warns about this before
installing.

## Layout

```
src/king_legacy_macro.py   app (UI, hotkeys, mouse, main loop)
src/klfm_vision.py         pure pixel detection (unit-tested)
tests/test_vision.py       headless tests for detection
tests/test_module_smoke.py import/logic tests with stubbed GUI deps
tests/test_loop.py         fishing-loop state machine with fake drivers
KingLegacyMacro.spec       PyInstaller bundle definition
build_macos.sh             end-to-end macOS build + dmg
run_dev.sh                 run straight from source
scripts/make_icns.sh       PNG -> .icns
.github/workflows/         CI build on macOS runners
```

Settings file:

```
~/Library/Application Support/KingLegacyFishMacro/KingLegacySettings.txt
```

## Caveats

* pynput's macOS keyboard backend calls Carbon TIS/TSM APIs from its listener
  thread; macOS 26+ hard-kills that with SIGTRAP. Since v1.0.2 the keyboard
  layout is computed once on the main thread at startup and cached.
* Built and unit-tested, but the `.app` itself could only be produced on a Mac;
  this repo was assembled on Linux, where PyInstaller cannot target macOS.
* Roblox's anti-cheat and macOS TCC can both refuse synthetic input. If clicks
  do nothing, check Accessibility permission first.
* Automating Roblox can violate its Terms of Service; bans are possible. Use
  at your own risk, as the original terms say.
* Not notarized. For distribution, sign with a Developer ID and notarize with
  `notarytool`.
