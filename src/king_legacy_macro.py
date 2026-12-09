#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""King Legacy Fishing Macro - macOS port.

Original Windows build: "King Legacy Fish Macro.exe" by AsphaltCake
(YouTube: https://www.youtube.com/@AsphaltCake).

This keeps the original UI, settings format and pixel-detection logic, but
replaces everything that was Windows-only:

  * win32api mouse_event     -> pynput mouse controller (Quartz events)
  * `keyboard` package       -> pynput global hotkeys (no root required)
  * win32gui window focusing -> removed (no focus hijacking)
  * shcore DPI calls         -> guarded to Windows
  * settings next to the exe -> ~/Library/Application Support on macOS

The detection helpers are pure functions so they can be unit-tested without
a display (see tests/test_vision.py).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import queue
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile

import tkinter as tk
from tkinter import ttk, messagebox

import numpy as np
from PIL import Image, ImageTk
from klfm_vision import find_bar_bounds, find_line_x, is_white_with_tolerance

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

APP_NAME = "King Legacy Fish Macro"
APP_DIR_NAME = "KingLegacyFishMacro"
SETTINGS_FILENAME = "KingLegacySettings.txt"

APP_VERSION_FALLBACK = "1.0.7"
GITHUB_REPO = "8Bit00/king-legacy-macro-mac"
UPDATE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"

MODIFIER_KEY_NAMES = {"shift", "ctrl", "alt", "cmd", "caps_lock"}

# Fishing-loop timings (seconds).
CATCH_BAR_LOST_TIMEOUT = 0.5  # bar seen, then gone -> fish caught
POST_CATCH_DELAY = 0.2  # pause between releasing and the next cast
POST_LINE_LOSS_DELAY = 0.2  # same, when the line vanishes
BITE_TIMEOUT = 15.0  # line found but no bar appears -> recast

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

DEFAULT_RESOLUTION = (2560, 1440)
DEFAULT_FISH_BOX = {"x": 820, "y": 992, "width": 921, "height": 39}
DEFAULT_HOTKEYS = {"start_stop": "f1", "change_area": "f2", "exit": "f3"}

YOUTUBE_URL = "https://www.youtube.com/@AsphaltCake?sub_confirmation=1"

# The Windows build silently opened YouTube and injected Tab/Tab/Enter on first
# launch to subscribe the user to the author's channel. That is surprising and
# it types into whatever window happens to be focused, so the port leaves it
# off unless the user explicitly opts in.
AUTO_SUBSCRIBE = os.environ.get("KLFM_AUTO_SUBSCRIBE", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

TERMS_TEXT = (
    "═════════════════════════════════════════════════════\n"
    "                    KING LEGACY FISHING MACRO\n"
    "                          by AsphaltCake\n"
    "═════════════════════════════════════════════════════\n"
    "\n"
    "By using this macro, you agree to the following:\n"
    "\n"
    "1. USAGE & LIABILITY\n"
    "   • This macro is for King Legacy fishing automation\n"
    "   • Author is NOT responsible for any issues\n"
    "   • No guarantee of functionality\n"
    "\n"
    "2. COMPLIANCE\n"
    "   • You are responsible for following game rules\n"
    "   • Use responsibly and at your own discretion\n"
    "\n"
    "3. CREDITS\n"
    "   • Original Author: AsphaltCake\n"
    "   • YouTube: https://www.youtube.com/@AsphaltCake\n"
    "   • If you share or modify, credit the original author\n"
    "\n"
    "By clicking OK, you accept these terms.\n"
    "═════════════════════════════════════════════════════\n"
)

_LOG_PATH = None


def log(message: str) -> None:
    """Print to the console (if one exists) and append to the log file.

    In a PyInstaller ``console=False`` (windowed) build on macOS/Windows,
    ``sys.stdout``/``sys.stderr`` are ``None``, so every write must be
    guarded - a bare ``print()`` there raises AttributeError and kills the
    app instantly.
    """
    stream = getattr(sys, "stdout", None) or getattr(sys, "stderr", None)
    if stream is not None:
        try:
            print(message, file=stream, flush=True)
        except Exception:  # pragma: no cover - closed/redirected streams
            pass
    if not _LOG_PATH:
        return
    try:
        with open(_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


def current_version() -> str:
    """The bundle's version, falling back to the constant when run from source."""
    if getattr(sys, "frozen", False):
        try:
            info_path = os.path.join(os.path.dirname(sys.executable), "..", "Info.plist")
            with open(info_path, "rb") as fh:
                version = plistlib.load(fh).get("CFBundleShortVersionString")
            if version:
                return str(version)
        except Exception:
            pass
    return APP_VERSION_FALLBACK


def version_tuple(text) -> tuple:
    """'v1.2.3' -> (1, 2, 3), tolerant of suffixes like '1.0.4-beta'."""
    parts = []
    for chunk in str(text).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


# --------------------------------------------------------------------------
# Paths / permissions
# --------------------------------------------------------------------------


def app_data_dir() -> str:
    if IS_MAC:
        return os.path.join(
            os.path.expanduser("~"), "Library", "Application Support", APP_DIR_NAME
        )
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_settings_path() -> str:
    """Get the correct path for the settings file, works with PyInstaller."""
    base = app_data_dir()
    try:
        os.makedirs(base, exist_ok=True)
    except OSError:
        pass
    return os.path.join(base, SETTINGS_FILENAME)


def legacy_settings_path():
    """Where the Windows build (or an older mac build) kept the settings."""
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), SETTINGS_FILENAME))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), SETTINGS_FILENAME))
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def open_macos_privacy_pane(pane: str) -> None:
    """Open the relevant System Settings privacy pane (macOS only)."""
    if not IS_MAC:
        return
    anchors = {
        "accessibility": "Privacy_Accessibility",
        "input_monitoring": "Privacy_ListenEvent",
        "screen": "Privacy_ScreenCapture",
    }
    try:
        subprocess.run(
            [
                "open",
                "x-apple.systempreferences:com.apple.preference.security?"
                + anchors.get(pane, "Privacy"),
            ],
            check=False,
        )
    except OSError as exc:
        log(f"Could not open System Settings: {exc}")


PERMISSION_ROWS = (
    ("accessibility", "Accessibility", "hotkeys and mouse clicks"),
    ("input_monitoring", "Input Monitoring", "seeing F1/F2/F3"),
    ("screen_recording", "Screen Recording", "reading the fish bar"),
)


def macos_permissions() -> dict:
    """Query the three TCC permissions the macro needs (macOS only).

    Returns a mapping of permission key -> bool, omitting entries that could
    not be queried on this OS.
    """
    result = {}
    if not IS_MAC:
        return result

    import ctypes

    try:
        cg = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreGraphics.framework/Versions/Current/CoreGraphics"
        )
        cg.CGPreflightListenEventAccess.restype = ctypes.c_bool
        cg.CGPreflightListenEventAccess.argtypes = []
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        cg.CGPreflightScreenCaptureAccess.argtypes = []
        result["input_monitoring"] = bool(cg.CGPreflightListenEventAccess())
        result["screen_recording"] = bool(cg.CGPreflightScreenCaptureAccess())
    except Exception as exc:  # pragma: no cover - depends on macOS version
        log(f"Could not query CoreGraphics permissions: {exc}")

    try:
        from HIServices import AXIsProcessTrusted

        result["accessibility"] = bool(AXIsProcessTrusted())
    except Exception as exc:  # pragma: no cover - pyobjc missing
        log(f"Could not query Accessibility permission: {exc}")

    return result


def permission_lines(status: dict):
    """Format the permission status as (lines, missing names)."""
    lines = []
    missing = []
    for key, label, why in PERMISSION_ROWS:
        if key not in status:
            continue
        ok = status[key]
        lines.append(f"{'✔' if ok else '✘'}  {label} — {why}")
        if not ok:
            missing.append(label)
    return lines, missing


# --------------------------------------------------------------------------
# Vision helpers live in klfm_vision.py (pure functions, unit-tested)
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Input backends (lazy imports so the module is importable on headless CI)
# --------------------------------------------------------------------------


def key_name_from_pynput(pkb, key):
    """Normalise a pynput key event to the lowercase names used in settings."""
    modifiers = {
        "ctrl_l": "ctrl",
        "ctrl_r": "ctrl",
        "shift_l": "shift",
        "shift_r": "shift",
        "alt_l": "alt",
        "alt_r": "alt",
        "alt_gr": "alt",
        "cmd_l": "cmd",
        "cmd_r": "cmd",
    }
    if isinstance(key, pkb.KeyCode):
        char = key.char
        return char.lower() if char else None
    return modifiers.get(key.name, key.name)


def pynput_key_from_name(pkb, name: str):
    """Map a settings key name ('f1', 'b', 'space', ...) to a pynput key."""
    if not name:
        return None
    name = name.strip().lower()
    aliases = {
        "escape": "esc",
        "return": "enter",
        "control": "ctrl",
        "command": "cmd",
        "super": "cmd",
        "win": "cmd",
        "meta": "cmd",
        "pageup": "page_up",
        "pagedown": "page_down",
        "del": "delete",
        "capslock": "caps_lock",
        " ": "space",
    }
    name = aliases.get(name, name)
    if len(name) == 1:
        return pkb.KeyCode.from_char(name)
    return getattr(pkb.Key, name, None)


def tk_keysym_to_name(keysym: str):
    """Map a Tk keysym ('F1', 'Return', 'b', ...) to our stored key name."""
    if not keysym:
        return None
    aliases = {
        "return": "enter",
        "kp_enter": "enter",
        "escape": "esc",
        "space": "space",
        "prior": "page_up",
        "next": "page_down",
        "control_l": "ctrl",
        "control_r": "ctrl",
        "shift_l": "shift",
        "shift_r": "shift",
        "alt_l": "alt",
        "alt_r": "alt",
        "option_l": "alt",
        "option_r": "alt",
        "command": "cmd",
        "meta_l": "cmd",
        "meta_r": "cmd",
        "caps_lock": "caps_lock",
        "delete": "delete",
        "backspace": "backspace",
        "tab": "tab",
        "insert": "insert",
        "home": "home",
        "end": "end",
        "up": "up",
        "down": "down",
        "left": "left",
        "right": "right",
    }
    ks = keysym.lower()
    if ks in aliases:
        return aliases[ks]
    if len(ks) == 1:
        return ks
    if ks.startswith("f") and ks[1:].isdigit():
        return ks
    return None


class UpdateChecker:
    """Checks GitHub Releases for a newer version and downloads the matching app.

    Results are delivered through the GUI event queue:
      ("update_none", tag), ("update_available", info),
      ("update_ready", info), ("update_error", message)
    """

    def __init__(self, events: "queue.Queue"):
        self._events = events
        self._busy = False
        self._lock = threading.Lock()

    def check(self, interactive: bool = False) -> None:
        with self._lock:
            if self._busy:
                return
            self._busy = True
        threading.Thread(
            target=self._check, args=(interactive,), daemon=True
        ).start()

    def _check(self, interactive: bool) -> None:
        try:
            request = urllib.request.Request(
                UPDATE_API,
                headers={
                    "User-Agent": f"KingLegacyFishMacro/{current_version()}",
                    "Accept": "application/vnd.github+json",
                },
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                release = json.load(response)

            tag = release.get("tag_name", "")
            log(f"Update check: latest={tag!r} current={current_version()!r}")
            if version_tuple(tag) <= version_tuple(current_version()):
                if interactive:
                    self._events.put(("update_none", tag))
                return

            version = tag.lstrip("vV")
            arch = "arm64" if platform.machine() == "arm64" else "x86_64"
            zip_name = f"KingLegacyFishMacro-{version}-{arch}.zip"
            sha_name = f"KingLegacyFishMacro-{version}-sha256.txt"
            assets = {
                asset.get("name"): asset.get("browser_download_url")
                for asset in release.get("assets", [])
            }
            if zip_name not in assets:
                self._events.put(
                    (
                        "update_error",
                        f"Release {tag} has no {zip_name} asset for this Mac.",
                    )
                )
                return
            self._events.put(
                (
                    "update_available",
                    {
                        "tag": tag,
                        "version": version,
                        "zip_name": zip_name,
                        "zip_url": assets[zip_name],
                        "sha_url": assets.get(sha_name),
                        "page": release.get("html_url", ""),
                    },
                )
            )
        except Exception as exc:
            log(f"Update check failed: {exc}")
            if interactive:
                self._events.put(("update_error", f"Could not check for updates:\n{exc}"))
        finally:
            with self._lock:
                self._busy = False

    def download(self, info: dict) -> None:
        threading.Thread(target=self._download, args=(info,), daemon=True).start()

    def _download(self, info: dict) -> None:
        try:
            workdir = tempfile.mkdtemp(prefix="klfm-update-")
            archive = os.path.join(workdir, info["zip_name"])
            log(f"Downloading update {info['tag']} -> {archive}")
            with urllib.request.urlopen(info["zip_url"], timeout=60) as response:
                with open(archive, "wb") as fh:
                    shutil.copyfileobj(response, fh)

            expected = self._expected_sha(info)
            if not expected:
                raise RuntimeError("release has no matching checksum")
            with open(archive, "rb") as fh:
                actual = hashlib.sha256(fh.read()).hexdigest()
            if actual != expected:
                raise RuntimeError("checksum mismatch, refusing to install")
            log("Update checksum verified")

            with zipfile.ZipFile(archive) as zf:
                zf.extractall(workdir)
            app_path = os.path.join(workdir, "King Legacy Fish Macro.app")
            if not os.path.isdir(app_path):
                raise RuntimeError("archive did not contain the app bundle")
            info = dict(info, app=app_path, temp=workdir)
            self._events.put(("update_ready", info))
        except Exception as exc:
            log(f"Update download failed: {exc}")
            self._events.put(("update_error", f"Update failed:\n{exc}"))

    @staticmethod
    def _expected_sha(info: dict):
        if not info.get("sha_url"):
            return None
        request = urllib.request.Request(
            info["sha_url"], headers={"User-Agent": "KingLegacyFishMacro"}
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            text = response.read().decode("utf-8", "replace")
        for line in text.splitlines():
            bits = line.split()
            if len(bits) == 2 and bits[1].lstrip("*") == info["zip_name"]:
                return bits[0].lower()
        return None


class MouseDriver:
    """Left-button press/release on the current cursor position."""

    def __init__(self):
        from pynput.mouse import Button, Controller

        self._button = Button.left
        self._mouse = Controller()
        self._down = False

    @property
    def is_down(self) -> bool:
        return self._down

    def press(self) -> None:
        if not self._down:
            self._mouse.press(self._button)
            self._down = True

    def release(self) -> None:
        if self._down:
            self._mouse.release(self._button)
            self._down = False


class ScreenCapture:
    """Thin wrapper around mss that keeps the BGRA numpy array."""

    def __init__(self):
        import mss

        if IS_MAC:
            # Capture at native Retina resolution instead of mss's default
            # "nominal" (downsampled) mode, so thin white line pixels are not
            # averaged into grey.
            try:
                import mss.darwin

                mss.darwin.IMAGE_OPTIONS = 0
            except Exception as exc:  # pragma: no cover
                log(f"Could not switch mss to native resolution: {exc}")

        self._sct = mss.mss()

    def grab(self, box: dict) -> np.ndarray:
        monitor = {
            "left": int(box["x"]),
            "top": int(box["y"]),
            "width": max(1, int(box["width"])),
            "height": max(1, int(box["height"])),
        }
        return np.asarray(self._sct.grab(monitor))

    def grab_full(self) -> Image.Image:
        shot = self._sct.grab(self._sct.monitors[1])
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def monitor_size(self):
        """Size of the primary display in mss units (points on macOS)."""
        monitor = self._sct.monitors[1]
        return int(monitor["width"]), int(monitor["height"])

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:  # pragma: no cover - best effort
            pass


def _patch_pynput_macos_tis():
    """Install a compatibility patch for pynput on macOS 26+.

    pynput's darwin keyboard backend calls Carbon TIS/TSM APIs
    (TISCopyCurrentKeyboardInputSource / TISGetInputSourceProperty) from its
    event-listener thread to build a keycode context. macOS 26+ asserts those
    APIs must be called on the main thread and kills the process with SIGTRAP
    (dispatch_assert_queue_fail inside TSMGetInputSourceProperty). We compute
    the context once here, on the main thread, and replace pynput's
    ``keycode_context`` with a cached version for the listener threads.
    """
    import contextlib

    from pynput._util import darwin as _util_darwin
    from pynput.keyboard import _darwin as _kbd_darwin

    # Run the TIS calls once, on the main thread, where macOS allows them.
    with _kbd_darwin.keycode_context() as context:
        cached = context

    @contextlib.contextmanager
    def _cached_keycode_context():
        yield cached

    _kbd_darwin.keycode_context = _cached_keycode_context
    _util_darwin.keycode_context = _cached_keycode_context
    log("pynput macOS TIS patch installed (keyboard context cached on main thread)")


class HotkeyService:
    """Global hotkeys on a background pynput listener.

    Events are delivered to a queue that the Tk thread polls, because Tk is
    not safe to touch from the listener thread.
    """

    def __init__(self, events: "queue.Queue"):
        self._events = events
        self._pkb = None
        self._listener = None
        self._bindings = {}
        self._capture_action = None
        self._lock = threading.Lock()

    def start(self) -> None:
        from pynput import keyboard as pkb

        self._pkb = pkb
        self._listener = pkb.Listener(on_press=self._on_press)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.stop()

    def set_bindings(self, bindings: dict) -> None:
        with self._lock:
            self._bindings = dict(bindings)

    def begin_capture(self, action: str) -> None:
        with self._lock:
            self._capture_action = action

    def cancel_capture(self) -> None:
        with self._lock:
            self._capture_action = None

    @property
    def is_trusted(self):
        """Whether the listener was granted Accessibility (None if unknown)."""
        return getattr(self._listener, "IS_TRUSTED", None)

    def _on_press(self, key) -> None:
        if self._pkb is None:
            return
        name = key_name_from_pynput(self._pkb, key)
        if not name:
            return
        with self._lock:
            capture = self._capture_action
            if capture is not None:
                self._capture_action = None
                self._events.put(("rebind", (capture, name)))
                return
            action = next(
                (a for a, bound in self._bindings.items() if bound == name), None
            )
        if action is not None:
            self._events.put(("action", action))


# --------------------------------------------------------------------------
# Area selector overlay
# --------------------------------------------------------------------------


class SingleBoxSelector:
    """Fullscreen overlay for selecting a single box area."""

    def __init__(
        self, parent, screenshot, initial_area, box_name, callback, scale=(1.0, 1.0)
    ):
        self.callback = callback
        self.screenshot = screenshot
        self.box_name = box_name
        # Tk may report screen units as points or backing pixels; mss captures
        # in points. Convert between the two so the saved box lands exactly
        # where it was drawn.
        self.scale_x, self.scale_y = scale
        self.window = tk.Toplevel(parent)
        self.window.attributes("-fullscreen", True)
        self.window.attributes("-topmost", True)
        self.screen_width = self.window.winfo_screenwidth()
        self.screen_height = self.window.winfo_screenheight()
        self._set_cursor("cross")

        # Retina displays return 2x pixel screenshots; Tk canvases work in
        # points, so scale the frozen image down before drawing it.
        if screenshot.size != (self.screen_width, self.screen_height):
            screenshot = screenshot.resize(
                (self.screen_width, self.screen_height), Image.LANCZOS
            )
        self.canvas = tk.Canvas(
            self.window,
            width=self.screen_width,
            height=self.screen_height,
            highlightthickness=0,
        )
        self.canvas.pack()
        self.photo = ImageTk.PhotoImage(screenshot)
        self.image_id = self.canvas.create_image(0, 0, image=self.photo, anchor="nw")

        # The selection is stored in *screen* coordinates. On macOS a Tk
        # fullscreen Toplevel can sit a few pixels lower than y=0 (menu bar /
        # title bar), so drawing and saving convert through this offset.
        self.offset_x = 0
        self.offset_y = 0
        self._sync_offset()

        self.x1 = initial_area["x"] / self.scale_x
        self.y1 = initial_area["y"] / self.scale_y
        self.x2 = self.x1 + initial_area["width"] / self.scale_x
        self.y2 = self.y1 + initial_area["height"] / self.scale_y
        self.dragging = False
        self.drag_corner = None
        self.drag_start_x = 0
        self.drag_start_y = 0
        self.resize_threshold = 10
        self.rect = self.canvas.create_rectangle(
            self.x1 - self.offset_x,
            self.y1 - self.offset_y,
            self.x2 - self.offset_x,
            self.y2 - self.offset_y,
            outline="#2196F3",
            width=3,
            fill="#2196F3",
            stipple="gray50",
        )
        self.label = self.canvas.create_text(
            (self.x1 + self.x2) // 2 - self.offset_x,
            self.y1 - 20 - self.offset_y,
            text=box_name,
            font=("Helvetica", 14, "bold"),
            fill="#2196F3",
        )
        self.handles = []
        self.update_box()
        self.window.bind("<Configure>", lambda e: self._sync_offset())

        instructions = (
            "Drag corners to resize | Drag box to move | "
            "Press ENTER to save | ESC to cancel"
        )
        self.canvas.create_text(
            self.screen_width // 2,
            30,
            text=instructions,
            font=("Helvetica", 12, "bold"),
            fill="white",
            tags="instructions",
        )
        self.canvas.bind("<Button-1>", self.on_mouse_down)
        self.canvas.bind("<B1-Motion>", self.on_mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_mouse_up)
        self.canvas.bind("<Motion>", self.on_mouse_move)
        self.window.bind("<Return>", lambda e: self.save_and_close())
        self.window.bind("<Escape>", lambda e: self.cancel())
        self.window.bind("<KP_Enter>", lambda e: self.save_and_close())
        self.window.lift()
        self.window.focus_force()

    def _sync_offset(self):
        """Keep the overlay drawing aligned with real screen coordinates."""
        self.window.update_idletasks()
        self.offset_x = self.window.winfo_rootx()
        self.offset_y = self.window.winfo_rooty()
        if hasattr(self, "image_id"):
            self.canvas.coords(self.image_id, -self.offset_x, -self.offset_y)
        if hasattr(self, "rect"):
            self.update_box()

    def _set_cursor(self, name: str) -> None:
        if IS_MAC and name in ("cross", "crosshair"):
            name = "crosshair"
        if IS_MAC and name.endswith("_corner"):
            name = "crosshair"
        try:
            self.window.configure(cursor=name)
        except tk.TclError:
            pass

    def create_handles(self):
        """Create corner handles."""
        handle_size = 12
        for handle in self.handles:
            self.canvas.delete(handle)
        self.handles.clear()
        corners = [
            (self.x1, self.y1),
            (self.x2, self.y1),
            (self.x1, self.y2),
            (self.x2, self.y2),
        ]
        for x, y in corners:
            cx = x - self.offset_x
            cy = y - self.offset_y
            handle = self.canvas.create_rectangle(
                cx - handle_size,
                cy - handle_size,
                cx + handle_size,
                cy + handle_size,
                fill="",
                outline="#2196F3",
                width=2,
            )
            self.handles.append(handle)
            corner_marker = self.canvas.create_rectangle(
                cx - 3, cy - 3, cx + 3, cy + 3, fill="red", outline="white", width=1
            )
            self.handles.append(corner_marker)
            self.handles.append(
                self.canvas.create_line(
                    cx - handle_size, cy, cx + handle_size, cy, fill="yellow", width=1
                )
            )
            self.handles.append(
                self.canvas.create_line(
                    cx, cy - handle_size, cx, cy + handle_size, fill="yellow", width=1
                )
            )

    def get_corner_at_position(self, x, y):
        """Determine which corner is near the cursor."""
        corners = {
            "nw": (self.x1, self.y1),
            "ne": (self.x2, self.y1),
            "sw": (self.x1, self.y2),
            "se": (self.x2, self.y2),
        }
        for corner, (cx, cy) in corners.items():
            if abs(x - cx) < self.resize_threshold:
                if abs(y - cy) < self.resize_threshold:
                    return corner
        return None

    def is_inside_box(self, x, y):
        """Check if point is inside the box (vertically, as in the original)."""
        return self.y1 < y < self.y2

    def on_mouse_down(self, event):
        """Handle mouse button press."""
        sx = event.x + self.offset_x
        sy = event.y + self.offset_y
        self.drag_start_x = sx
        self.drag_start_y = sy
        corner = self.get_corner_at_position(sx, sy)
        if corner:
            self.dragging = True
            self.drag_corner = corner
            return
        if self.is_inside_box(sx, sy):
            self.dragging = True
            self.drag_corner = "move"

    def on_mouse_drag(self, event):
        """Handle mouse drag."""
        if not self.dragging:
            return
        sx = event.x + self.offset_x
        sy = event.y + self.offset_y
        dx = sx - self.drag_start_x
        dy = sy - self.drag_start_y
        if self.drag_corner == "move":
            self.x1 += dx
            self.y1 += dy
            self.x2 += dx
            self.y2 += dy
        elif self.drag_corner == "nw":
            self.x1 = sx
            self.y1 = sy
        elif self.drag_corner == "ne":
            self.x2 = sx
            self.y1 = sy
        elif self.drag_corner == "sw":
            self.x1 = sx
            self.y2 = sy
        elif self.drag_corner == "se":
            self.x2 = sx
            self.y2 = sy
        if self.x1 > self.x2:
            self.x1, self.x2 = self.x2, self.x1
        if self.y1 > self.y2:
            self.y1, self.y2 = self.y2, self.y1
        self.update_box()
        self.drag_start_x = sx
        self.drag_start_y = sy

    def on_mouse_up(self, event):
        """Handle mouse button release."""
        self.dragging = False
        self.drag_corner = None

    def on_mouse_move(self, event):
        """Handle mouse movement."""
        sx = event.x + self.offset_x
        sy = event.y + self.offset_y
        corner = self.get_corner_at_position(sx, sy)
        if corner:
            cursors = {
                "se": "bottom_right_corner",
                "sw": "bottom_left_corner",
                "ne": "top_right_corner",
                "nw": "top_left_corner",
            }
            self._set_cursor(cursors.get(corner, "cross"))
            return
        if self.is_inside_box(sx, sy):
            self._set_cursor("fleur")
            return
        self._set_cursor("cross")

    def update_box(self):
        """Update box and label positions (screen coords -> canvas coords)."""
        ox, oy = self.offset_x, self.offset_y
        self.canvas.coords(
            self.rect, self.x1 - ox, self.y1 - oy, self.x2 - ox, self.y2 - oy
        )
        self.canvas.coords(
            self.label,
            (self.x1 + self.x2) // 2 - ox,
            self.y1 - 20 - oy,
        )
        self.create_handles()

    def save_and_close(self):
        """Save coordinates and close."""
        self._sync_offset()
        coords = {
            "x": int(round(self.x1 * self.scale_x)),
            "y": int(round(self.y1 * self.scale_y)),
            "width": int(round((self.x2 - self.x1) * self.scale_x)),
            "height": int(round((self.y2 - self.y1) * self.scale_y)),
        }
        if self.callback:
            self.callback(coords)
        self.window.destroy()

    def cancel(self):
        """Close without saving."""
        self.window.destroy()


# --------------------------------------------------------------------------
# Main GUI
# --------------------------------------------------------------------------


class MacroGUI:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_NAME)
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)

        self.is_running = False
        self.change_area_enabled = False
        self.area_selector = None
        self.main_loop_thread = None
        self._run_token = None
        self.settings_file = get_settings_path()
        self.hotkeys = dict(DEFAULT_HOTKEYS)
        self.default_resolution = DEFAULT_RESOLUTION
        self.default_fish_box = dict(DEFAULT_FISH_BOX)
        self.fish_box = dict(DEFAULT_FISH_BOX)
        self.rebinding_key = None
        self.app_version = current_version()

        self._events = queue.Queue()
        if IS_MAC:
            try:
                _patch_pynput_macos_tis()
            except Exception as exc:  # pragma: no cover - depends on pynput internals
                log(f"Could not install pynput macOS patch: {exc}")
        self._input = MouseDriver()
        self._hotkeys = HotkeyService(self._events)
        self._updates = UpdateChecker(self._events)

        self.load_settings()
        self.setup_gui()
        self.root.update_idletasks()
        self.root.minsize(self.root.winfo_reqwidth(), self.root.winfo_reqheight())
        self._hotkeys.set_bindings(self.hotkeys)
        try:
            self._hotkeys.start()
        except Exception as exc:  # pragma: no cover - depends on TCC
            messagebox.showwarning(
                APP_NAME,
                "Global hotkeys could not start.\n\n"
                f"{exc}\n\n"
                "Grant Accessibility permission to this app and restart it.",
                parent=self.root,
            )
        self.root.protocol("WM_DELETE_WINDOW", self.exit_program)
        self.root.bind("<KeyPress>", self._on_tk_keypress)
        self.root.after(40, self._poll_events)
        self.root.after(1500, self._check_permissions)
        self.root.after(3000, lambda: self._updates.check(interactive=False))

    # -- UI ---------------------------------------------------------------

    def setup_gui(self):
        main_frame = ttk.Frame(self.root, padding="18")
        main_frame.grid(row=0, column=0, sticky="nsew")
        main_frame.grid_columnconfigure(0, weight=1)
        header = ttk.Label(main_frame, text="Hotkeys", font=("Helvetica", 12, "bold"))
        header.grid(row=0, column=0, columnspan=3, pady=(0, 12))

        ttk.Label(main_frame, text="Start/Stop:").grid(
            row=1, column=0, sticky=tk.W, pady=5
        )
        self.start_stop_label = ttk.Label(
            main_frame,
            text=self.hotkeys["start_stop"].upper(),
            font=("Helvetica", 10, "bold"),
            width=9,
            relief=tk.SUNKEN,
            anchor=tk.CENTER,
        )
        self.start_stop_label.grid(row=1, column=1, padx=8)
        self.start_stop_btn = ttk.Button(
            main_frame,
            text="Rebind",
            width=7,
            command=lambda: self.start_rebind("start_stop"),
        )
        self.start_stop_btn.grid(row=1, column=2, padx=2)

        ttk.Label(main_frame, text="Change Area:").grid(
            row=2, column=0, sticky=tk.W, pady=5
        )
        self.change_area_label = ttk.Label(
            main_frame,
            text=self.hotkeys["change_area"].upper(),
            font=("Helvetica", 10, "bold"),
            width=9,
            relief=tk.SUNKEN,
            anchor=tk.CENTER,
        )
        self.change_area_label.grid(row=2, column=1, padx=8)
        self.change_area_btn = ttk.Button(
            main_frame,
            text="Rebind",
            width=7,
            command=lambda: self.start_rebind("change_area"),
        )
        self.change_area_btn.grid(row=2, column=2, padx=2)

        ttk.Label(main_frame, text="Exit:").grid(
            row=3, column=0, sticky=tk.W, pady=5
        )
        self.exit_label = ttk.Label(
            main_frame,
            text=self.hotkeys["exit"].upper(),
            font=("Helvetica", 10, "bold"),
            width=9,
            relief=tk.SUNKEN,
            anchor=tk.CENTER,
        )
        self.exit_label.grid(row=3, column=1, padx=8)
        self.exit_btn = ttk.Button(
            main_frame,
            text="Rebind",
            width=7,
            command=lambda: self.start_rebind("exit"),
        )
        self.exit_btn.grid(row=3, column=2, padx=2)

        self.status_label = ttk.Label(
            main_frame, text="Status: Stopped", foreground="red"
        )
        self.status_label.grid(row=4, column=0, columnspan=2, pady=(16, 0), sticky=tk.W)

        tools = ttk.Frame(main_frame)
        tools.grid(row=4, column=2, pady=(16, 0), sticky=tk.E)
        ttk.Button(tools, text="Setup…", width=7, command=self.show_help).grid(
            row=0, column=0, padx=(0, 4)
        )
        ttk.Button(
            tools,
            text="Updates",
            width=8,
            command=lambda: self._updates.check(interactive=True),
        ).grid(row=0, column=1)

        # Direct controls: these also work when global hotkeys are blocked by
        # macOS permissions (the hotkeys stay available as shortcuts).
        controls = ttk.Frame(main_frame)
        controls.grid(row=5, column=0, columnspan=3, pady=(14, 0))
        ttk.Button(
            controls, text="Start / Stop", width=12, command=self.toggle_start_stop
        ).grid(row=0, column=0, padx=4)
        ttk.Button(
            controls, text="Change Area", width=12, command=self.toggle_change_area
        ).grid(row=0, column=1, padx=4)
        ttk.Button(controls, text="Exit", width=8, command=self.exit_program).grid(
            row=0, column=2, padx=4
        )

    def _permission_status(self):
        """Permissions, with the live event-tap result taking precedence.

        AXIsProcessTrusted() can report stale/False results (especially after
        an update changes the ad-hoc signature) even when the hotkey tap is
        actually working, so a trusted listener overrides it.
        """
        status = macos_permissions()
        if self._hotkeys.is_trusted is True:
            status["accessibility"] = True
        return status

    def show_help(self):
        status = self._permission_status()
        lines, missing = permission_lines(status)
        status_text = "\n".join(lines) if lines else "Permission status unavailable."

        text = (
            "macOS permissions for this app:\n\n"
            f"{status_text}\n\n"
            "Enable missing items in System Settings › Privacy & Security.\n"
            "If the app is already listed, remove it with − and add it again "
            "with + — the signature changes with each build, so macOS may be "
            "holding a stale grant. Then quit and reopen the macro.\n\n"
            "Usage: stand in front of water, press CHANGE AREA (F2), drag the "
            "box over the fishing bar so the top edge just touches the white "
            "line, press ENTER, then press START/STOP (F1).\n\n"
            "Turn off camera shake in the game, or detection will break."
        )
        answer = messagebox.askokcancel(
            "Setup & Permissions",
            text + "\n\nOpen the relevant System Settings panes now?",
            parent=self.root,
        )
        if answer:
            for pane in ("accessibility", "input_monitoring", "screen"):
                open_macos_privacy_pane(pane)

    def _check_permissions(self):
        """Warn once at startup when macOS is blocking the macro."""
        if not IS_MAC:
            return
        status = self._permission_status()
        lines, missing = permission_lines(status)
        log("macOS permissions: " + (", ".join(lines) if lines else "unknown"))
        log(f"Global hotkey listener trusted: {self._hotkeys.is_trusted}")
        if not missing:
            return
        answer = messagebox.askokcancel(
            APP_NAME,
            "macOS is blocking parts of the macro:\n\n"
            + "\n".join(lines)
            + "\n\nAllow “King Legacy Fish Macro” in System Settings › "
            "Privacy & Security for the items marked ✘, then quit and reopen "
            "the app.\n\n"
            "Tip: if the app is already listed there, remove it with − and "
            "add it again with + (each build has a new signature).\n\n"
            "Open System Settings now?",
            parent=self.root,
        )
        if answer:
            for pane in ("accessibility", "input_monitoring", "screen"):
                open_macos_privacy_pane(pane)
        self.root.after(5000, self._recheck_permissions)

    def _recheck_permissions(self):
        """Pick up permissions granted while the app is running."""
        _lines, missing = permission_lines(self._permission_status())
        if missing:
            self.root.after(5000, self._recheck_permissions)
            return
        log("All macOS permissions granted; restarting the hotkey listener")
        try:
            self._hotkeys.stop()
            self._hotkeys.start()
            self._hotkeys.set_bindings(self.hotkeys)
        except Exception as exc:  # pragma: no cover
            log(f"Could not restart hotkey listener: {exc}")
        log("Hotkeys re-enabled automatically")

    def _on_tk_keypress(self, event):
        """Capture a rebind key while the macro window itself has focus.

        This works even when the global (pynput) listener lacks permission,
        so rebinding never leaves the UI stuck.
        """
        if self.rebinding_key is None:
            return None
        name = tk_keysym_to_name(event.keysym)
        if not name:
            return None
        self._apply_rebind(self.rebinding_key, name)
        return "break"

    def _poll_events(self):
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "action":
                    self._handle_hotkey(payload)
                elif kind == "rebind":
                    self._apply_rebind(*payload)
                elif kind == "error":
                    token, message = payload
                    if token is not self._run_token:
                        continue
                    self.is_running = False
                    self.status_label.config(text="Status: Stopped", foreground="red")
                    messagebox.showerror(APP_NAME, message, parent=self.root)
                elif kind == "update_none":
                    messagebox.showinfo(
                        APP_NAME,
                        f"You're up to date (v{self.app_version}).",
                        parent=self.root,
                    )
                elif kind == "update_available":
                    self._prompt_update(payload)
                elif kind == "update_ready":
                    self._install_update(payload)
                elif kind == "update_error":
                    messagebox.showwarning(APP_NAME, payload, parent=self.root)
        except queue.Empty:
            pass
        self.root.after(40, self._poll_events)

    def _handle_hotkey(self, action):
        log(f"Hotkey: {action}")
        if action == "start_stop":
            self.toggle_start_stop()
        elif action == "change_area":
            self.toggle_change_area()
        elif action == "exit":
            self.exit_program()

    # -- Updates ----------------------------------------------------------

    def _prompt_update(self, info):
        log(f"Update available: {info['tag']} ({info['zip_name']})")
        answer = messagebox.askyesno(
            APP_NAME,
            f"Version {info['version']} is available "
            f"(you have {self.app_version}).\n\n"
            "Download and install it now? The app will restart.\n\n"
            "macOS may ask you to re-grant Accessibility, Input Monitoring and "
            "Screen Recording after the update, because each build is ad-hoc "
            "signed and has a new signature.",
            parent=self.root,
        )
        if answer:
            log("Update accepted; downloading")
            self._updates.download(info)
        else:
            log("Update postponed")

    def _install_update(self, info):
        if not getattr(sys, "frozen", False):
            subprocess.run(["open", info["temp"]], check=False)
            messagebox.showinfo(
                APP_NAME,
                "The update was downloaded, but this copy is running from "
                "source. Install it manually.",
                parent=self.root,
            )
            return

        bundle = os.path.abspath(
            os.path.join(os.path.dirname(sys.executable), "..", "..")
        )
        if not os.access(os.path.dirname(bundle), os.W_OK):
            subprocess.run(["open", "-R", info["app"]], check=False)
            messagebox.showinfo(
                APP_NAME,
                "The update was downloaded but this app cannot write to its "
                "folder.\n\nDrag the new app into Applications yourself.",
                parent=self.root,
            )
            return

        script_path = os.path.join(info["temp"], "install.sh")
        script = (
            "#!/bin/bash\n"
            "sleep 2\n"
            f"rm -rf {shlex.quote(bundle)}\n"
            f"ditto {shlex.quote(info['app'])} {shlex.quote(bundle)}\n"
            f"xattr -dr com.apple.quarantine {shlex.quote(bundle)} 2>/dev/null\n"
            f"rm -rf {shlex.quote(info['temp'])}\n"
            f"open {shlex.quote(bundle)}\n"
        )
        try:
            with open(script_path, "w", encoding="utf-8") as fh:
                fh.write(script)
            os.chmod(script_path, 0o755)
        except OSError as exc:
            messagebox.showerror(
                APP_NAME,
                f"Could not prepare the update:\n{exc}",
                parent=self.root,
            )
            return

        log(f"Applying update {info['tag']} and restarting")
        subprocess.Popen(
            ["/bin/bash", script_path],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.exit_program()

    # -- Hotkeys ----------------------------------------------------------

    def start_rebind(self, key_name):
        """Start the rebinding process for a specific hotkey."""
        if self.rebinding_key is not None:
            return
        self.rebinding_key = key_name
        label = {
            "start_stop": self.start_stop_label,
            "change_area": self.change_area_label,
            "exit": self.exit_label,
        }[key_name]
        label.config(text="Press key...", foreground="blue")
        for button in (self.start_stop_btn, self.change_area_btn, self.exit_btn):
            button.config(state=tk.DISABLED)
        self._hotkeys.begin_capture(key_name)
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def _apply_rebind(self, key_name, new_key):
        if self.rebinding_key is None or key_name != self.rebinding_key:
            return
        if new_key in MODIFIER_KEY_NAMES:
            log(f"Ignoring modifier-only rebind: {new_key!r}")
            return
        self.hotkeys[key_name] = new_key
        label = {
            "start_stop": self.start_stop_label,
            "change_area": self.change_area_label,
            "exit": self.exit_label,
        }[key_name]
        label.config(text=new_key.upper(), foreground="black")
        for button in (self.start_stop_btn, self.change_area_btn, self.exit_btn):
            button.config(state=tk.NORMAL)
        self.rebinding_key = None
        self._hotkeys.cancel_capture()
        self._hotkeys.set_bindings(self.hotkeys)
        self.save_settings()

    def setup_hotkeys(self):
        self._hotkeys.set_bindings(self.hotkeys)

    # -- Start / area -----------------------------------------------------

    def toggle_start_stop(self):
        """Toggle the main loop on/off."""
        self.is_running = not self.is_running
        if self.is_running:
            self.status_label.config(text="Status: Running", foreground="green")
            # A stale loop may still be finishing its last sleep; the token
            # makes it exit instead of overlapping with the new one.
            self._run_token = object()
            self.main_loop_thread = threading.Thread(
                target=self.main_loop, args=(self._run_token,), daemon=True
            )
            self.main_loop_thread.start()
            return
        self.status_label.config(text="Status: Stopped", foreground="red")

    def toggle_change_area(self):
        """Toggle change area on/off - opens/closes the area selector."""
        self.change_area_enabled = not self.change_area_enabled
        if self.change_area_enabled:
            log("Change Area: ON - Opening area selector...")
            self.open_area_selector()
            return
        log("Change Area: OFF - Saving and closing area selector...")
        selector = self.area_selector
        if selector and selector.window.winfo_exists():
            coords = {
                "x": int(selector.x1),
                "y": int(selector.y1),
                "width": int(selector.x2 - selector.x1),
                "height": int(selector.y2 - selector.y1),
            }
            self._store_fish_box(coords)
            selector.window.destroy()
            self.area_selector = None
        self.change_area_enabled = False

    def open_area_selector(self):
        """Open the area selector with a frozen screenshot."""
        if self.area_selector is not None:
            return
        try:
            capture = ScreenCapture()
            try:
                monitor_w, monitor_h = capture.monitor_size()
                screenshot = capture.grab_full()
            finally:
                capture.close()
        except Exception as exc:
            self.change_area_enabled = False
            messagebox.showerror(
                APP_NAME,
                "Could not capture the screen.\n\n"
                f"{exc}\n\n"
                "Grant Screen Recording permission to this app in "
                "System Settings › Privacy & Security, then restart it.",
                parent=self.root,
            )
            return

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        scale = (
            monitor_w / screen_w if screen_w else 1.0,
            monitor_h / screen_h if screen_h else 1.0,
        )
        log(
            f"Area selector: tk screen {screen_w}x{screen_h}, "
            f"capture {monitor_w}x{monitor_h}, scale {scale[0]:.3f}x{scale[1]:.3f}"
        )
        self.area_selector = SingleBoxSelector(
            self.root,
            screenshot,
            self.fish_box,
            "Fish Box",
            self.on_area_selected,
            scale=scale,
        )

    def close_area_selector(self):
        """Close the area selector without saving."""
        if self.area_selector and self.area_selector.window.winfo_exists():
            self.area_selector.window.destroy()
        self.area_selector = None
        self.change_area_enabled = False

    def on_area_selected(self, coords):
        """Callback when area is selected and saved."""
        self._store_fish_box(coords)
        self.area_selector = None
        self.change_area_enabled = False

    def _store_fish_box(self, coords):
        self.fish_box = coords
        self.save_settings()
        log(
            "Fish Box saved: x={x}, y={y}, width={width}, height={height}".format(
                **coords
            )
        )

    # -- Detection loop ---------------------------------------------------

    def is_white_with_tolerance(self, r, g, b, tolerance=3):
        """Check if pixel is white within tolerance."""
        return is_white_with_tolerance(r, g, b, tolerance)

    def _ensure_cursor_in_box(self):
        """Put the cursor over the fishing area before casting.

        The macro presses at the current pointer position, so starting it with
        the Start button (cursor on the app) would click the app instead of the
        game. Moving the pointer into the fish box puts it over the water.
        """
        try:
            from pynput.mouse import Controller

            mouse = Controller()
            x, y = mouse.position
        except Exception as exc:  # pragma: no cover - depends on TCC
            log(f"Could not read cursor position: {exc}")
            return
        box = self.fish_box
        inside = (
            box["x"] <= x <= box["x"] + box["width"]
            and box["y"] <= y <= box["y"] + box["height"]
        )
        if inside:
            return
        target = (
            int(box["x"] + box["width"] // 2),
            int(box["y"] + box["height"] // 2),
        )
        try:
            mouse.position = target
            log(f"Cursor moved into the fish box at {target}")
        except Exception as exc:  # pragma: no cover
            log(f"Could not move cursor: {exc}")

    def _cast_rod(self):
        """Cast the fishing rod by holding left click briefly."""
        log("Casting rod...")
        self._input.press()
        time.sleep(0.5)
        self._input.release()
        log("Rod cast!")

    def main_loop(self, token=None):
        """Main loop that runs when Start/Stop is active."""
        log("Main loop started")
        offset = None
        calibrated = False
        last_line_found_time = time.time()
        fishing_state = "idle"
        last_status = 0.0
        bar_seen_in_session = False
        last_bar_seen = time.time()
        tracking_started = time.time()

        capture = None
        try:
            self._ensure_cursor_in_box()
            self._cast_rod()
            fishing_state = "waiting_for_line"
            last_line_found_time = time.time()
            capture = ScreenCapture()

            while self.is_running and self._run_token is token:
                img = capture.grab(self.fish_box)
                # Coordinates must be in the same space as bar_x below, which
                # is absolute (fish box x + pixel offset). The original macro
                # did the same; comparing a relative line_x against an absolute
                # bar_x made the macro hold the button forever (never fish).
                line_rel = find_line_x(img)
                line_x = (
                    None
                    if line_rel is None
                    else int(self.fish_box["x"] + line_rel)
                )
                found_line = line_x is not None

                if not found_line:
                    if fishing_state == "waiting_for_line":
                        elapsed = time.time() - last_line_found_time
                        if elapsed > 20:
                            log(
                                f"No line detected for {elapsed:.1f}s "
                                "- clicking once then recasting..."
                            )
                            log("Recasting...")
                            self._cast_rod()
                            fishing_state = "waiting_for_line"
                            last_line_found_time = time.time()
                            calibrated = False
                            offset = None
                    elif fishing_state == "tracking":
                        log("Line disappeared - fish caught; recasting...")
                        time.sleep(POST_LINE_LOSS_DELAY)
                        self._cast_rod()
                        fishing_state = "waiting_for_line"
                        last_line_found_time = time.time()
                        calibrated = False
                        offset = None
                        bar_seen_in_session = False
                    self._input.release()
                    continue

                if fishing_state == "waiting_for_line":
                    log("Line detected! Starting to track...")
                    fishing_state = "tracking"
                    tracking_started = time.time()
                    bar_seen_in_session = False
                last_line_found_time = time.time()

                left_bar_pos, right_bar_pos = find_bar_bounds(img)
                found_bar = right_bar_pos is not None

                if found_bar:
                    if not bar_seen_in_session:
                        log("Catch bar detected")
                    bar_seen_in_session = True
                    last_bar_seen = time.time()
                elif fishing_state == "tracking":
                    # The white line can be a static marker that never
                    # disappears, so a catch is also detected by the bar going
                    # away after it was visible. Without this the macro fishes
                    # once and then waits forever.
                    if (
                        bar_seen_in_session
                        and time.time() - last_bar_seen > CATCH_BAR_LOST_TIMEOUT
                    ):
                        log("Catch bar gone - fish caught; recasting...")
                        self._input.release()
                        time.sleep(POST_CATCH_DELAY)
                        self._cast_rod()
                        fishing_state = "waiting_for_line"
                        last_line_found_time = time.time()
                        calibrated = False
                        offset = None
                        bar_seen_in_session = False
                        continue
                    if (
                        not bar_seen_in_session
                        and time.time() - tracking_started > BITE_TIMEOUT
                    ):
                        log(
                            f"No catch bar for {BITE_TIMEOUT:.0f}s "
                            "- recasting..."
                        )
                        self._input.release()
                        self._cast_rod()
                        fishing_state = "waiting_for_line"
                        last_line_found_time = time.time()
                        calibrated = False
                        offset = None
                        continue

                if found_bar and not calibrated:
                    log("Calibrating bar offset...")
                    if left_bar_pos is not None:
                        width = right_bar_pos - left_bar_pos
                        offset = width // 2
                        calibrated = True
                        log(
                            f"Calibrated - Left: {left_bar_pos}, "
                            f"Right: {right_bar_pos}, Width: {width}, "
                            f"Offset: {offset}"
                        )

                bar_x = None
                if found_bar and calibrated:
                    bar_x = self.fish_box["x"] + right_bar_pos - offset

                if found_bar and calibrated and bar_x is not None:
                    if bar_x < line_x:
                        if not self._input.is_down:
                            log(f"Hold: bar {bar_x} < line {line_x}")
                        self._input.press()
                    elif bar_x >= line_x:
                        if self._input.is_down:
                            log(f"Release: bar {bar_x} >= line {line_x}")
                        self._input.release()
                else:
                    self._input.release()

                now = time.time()
                if now - last_status >= 0.5:
                    last_status = now
                    log(f"Line: {line_x} | Bar: {bar_x if bar_x is not None else 'Not found'}")
        except Exception as exc:  # pragma: no cover - depends on TCC
            log(f"Main loop error: {exc}")
            self._input.release()
            if self._run_token is token:
                self.is_running = False
            self._events.put(
                (
                    "error",
                    (
                        token,
                        "The fishing loop stopped:\n\n"
                        f"{exc}\n\n"
                        "If this mentions screen capture, grant Screen Recording "
                        "permission and restart the macro.",
                    ),
                )
            )
        finally:
            self._input.release()
            if capture is not None:
                capture.close()
            log("Main loop stopped")

    # -- Settings ---------------------------------------------------------

    def load_settings(self):
        """Load settings from file (migrating an old in-place file on macOS)."""
        path = get_settings_path()
        if not os.path.exists(path):
            legacy = legacy_settings_path()
            if legacy and os.path.abspath(legacy) != os.path.abspath(path):
                try:
                    shutil.copyfile(legacy, path)
                    log(f"Migrated settings from {legacy}")
                except OSError:
                    pass
        self.settings_file = path

        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                self.hotkeys = _sanitise_hotkeys(data.get("hotkeys", self.hotkeys))
                box = data.get("fish_box", self.fish_box)
                self.fish_box = _sanitise_box(box, self.fish_box)
                log(f"Settings loaded from {path}")
            except Exception as exc:
                log(f"Error loading settings: {exc}")
            return

        log("First launch detected - scaling default fish box to current resolution...")
        self.scale_fish_box_to_resolution()
        self.save_settings()

    def scale_fish_box_to_resolution(self):
        """Scale the fish box from default resolution to current resolution."""
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        default_width, default_height = self.default_resolution
        scale_x = screen_width / default_width
        scale_y = screen_height / default_height
        self.fish_box = {
            "x": int(self.default_fish_box["x"] * scale_x),
            "y": int(self.default_fish_box["y"] * scale_y),
            "width": int(self.default_fish_box["width"] * scale_x),
            "height": int(self.default_fish_box["height"] * scale_y),
        }
        log(
            f"Scaled from {default_width}x{default_height} to "
            f"{screen_width}x{screen_height}"
        )
        log(
            "Fish Box: x={x}, y={y}, width={width}, height={height}".format(
                **self.fish_box
            )
        )

    def save_settings(self):
        """Save settings to file."""
        try:
            with open(self.settings_file, "w", encoding="utf-8") as fh:
                json.dump(
                    {"fish_box": self.fish_box, "hotkeys": self.hotkeys},
                    fh,
                    indent=4,
                )
            log(f"Settings saved to {self.settings_file}")
        except Exception as exc:
            log(f"Error saving settings: {exc}")

    def exit_program(self):
        """Exit the program."""
        self.is_running = False
        self.save_settings()
        self._hotkeys.stop()
        self._input.release()
        try:
            self.root.quit()
            self.root.destroy()
        except tk.TclError:
            pass


def _sanitise_hotkeys(raw) -> dict:
    hotkeys = dict(DEFAULT_HOTKEYS)
    if isinstance(raw, dict):
        for action in hotkeys:
            value = raw.get(action)
            if isinstance(value, str) and value.strip():
                value = value.strip().lower()
                # A bare modifier cannot be a usable hotkey (and older builds
                # could save one when the user pressed Cmd during a rebind).
                if value not in MODIFIER_KEY_NAMES:
                    hotkeys[action] = value
    return hotkeys


def _sanitise_box(raw, fallback) -> dict:
    if not isinstance(raw, dict):
        return dict(fallback)
    try:
        box = {key: int(raw[key]) for key in ("x", "y", "width", "height")}
    except (KeyError, TypeError, ValueError):
        return dict(fallback)
    if box["width"] <= 0 or box["height"] <= 0:
        return dict(fallback)
    return box


# --------------------------------------------------------------------------
# Startup
# --------------------------------------------------------------------------


def check_first_launch_and_terms(root):
    """Check if this is first launch and show terms if needed."""
    settings_file = get_settings_path()
    if os.path.exists(settings_file):
        return True, False

    log("First launch detected - showing Terms of Use...")
    result = messagebox.askokcancel(
        "Terms of Use - King Legacy Fishing Macro",
        TERMS_TEXT,
        icon="info",
        parent=root,
    )
    if result:
        log("Terms accepted!")
        return True, True
    log("Terms declined. Exiting...")
    return False, False


def _auto_subscribe():
    """Opt-in only: the original first-launch YouTube subscribe sequence."""
    log("Opening YouTube channel in browser...")
    webbrowser.open(YOUTUBE_URL)
    time.sleep(4)
    try:
        from pynput import keyboard as pkb

        controller = pkb.Controller()
        controller.press(pkb.Key.tab)
        controller.release(pkb.Key.tab)
        time.sleep(0.2)
        controller.press(pkb.Key.tab)
        controller.release(pkb.Key.tab)
        time.sleep(0.2)
        controller.press(pkb.Key.enter)
        controller.release(pkb.Key.enter)
        time.sleep(0.5)
        combo = pkb.Key.cmd if IS_MAC else pkb.Key.ctrl
        with controller.pressed(combo):
            controller.press("w")
            controller.release("w")
        log("Subscribe sequence executed.")
    except Exception as exc:
        log(f"Auto-subscribe error: {exc}")


def main():
    global _LOG_PATH
    if IS_MAC:
        log_dir = os.path.join(os.path.expanduser("~"), "Library", "Logs")
        try:
            os.makedirs(log_dir, exist_ok=True)
            _LOG_PATH = os.path.join(log_dir, "KingLegacyFishMacro.log")
        except OSError:  # pragma: no cover
            _LOG_PATH = None

    # Log crashes from worker threads too.
    threading.excepthook = lambda args: log(
        f"Unhandled exception in thread {args.thread}: {args.exc_value!r}"
    )

    try:
        _run_app()
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover - only on real failures
        _report_fatal(exc)
        raise


def _run_app():
    log("Starting King Legacy Fish Macro...")
    if IS_WIN:
        # Keep the original DPI behaviour on Windows; harmless no-op elsewhere.
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    root = tk.Tk()
    root.withdraw()

    terms_accepted, is_first_launch = check_first_launch_and_terms(root)
    if not terms_accepted:
        root.destroy()
        sys.exit(0)

    root.deiconify()

    if is_first_launch and AUTO_SUBSCRIBE:
        try:
            _auto_subscribe()
        except Exception as exc:
            log(f"Auto-subscribe error: {exc}")

    log("Creating main window...")
    MacroGUI(root)
    log("Entering main loop")
    root.mainloop()
    log("Main loop exited")


def _report_fatal(exc):
    """Last-chance error reporting for a windowed (console-less) app."""
    import traceback

    log(f"FATAL startup error: {traceback.format_exc()}")
    try:
        dialog = tk.Tk()
        dialog.withdraw()
        messagebox.showerror(
            APP_NAME,
            "The app stopped unexpectedly:\n\n"
            f"{exc}\n\n"
            "Details were written to:\n"
            "~/Library/Logs/KingLegacyFishMacro.log",
        )
        dialog.destroy()
    except Exception:
        pass


if __name__ == "__main__":
    main()
