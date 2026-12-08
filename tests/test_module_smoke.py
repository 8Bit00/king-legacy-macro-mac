# -*- coding: utf-8 -*-
"""Import-smoke tests for the GUI module.

We stub tkinter/PIL.ImageTk so the module can be imported on a headless Linux
box without Tk libraries installed. Only the pure helpers are exercised.
"""

import importlib
import io
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


def _install_stubs():
    tk = types.ModuleType("tkinter")
    for name in (
        "Tk",
        "Toplevel",
        "Canvas",
        "W",
        "E",
        "N",
        "S",
        "SUNKEN",
        "CENTER",
        "NORMAL",
        "DISABLED",
        "TclError",
    ):
        setattr(tk, name, object if name not in {"W", "E", "N", "S"} else "w")
    tk.TclError = type("TclError", (Exception,), {})

    ttk = types.ModuleType("tkinter.ttk")
    for name in ("Frame", "Label", "Button"):
        setattr(ttk, name, object)
    tk.ttk = ttk

    messagebox = types.ModuleType("tkinter.messagebox")
    for name in ("askokcancel", "showwarning", "showerror"):
        setattr(messagebox, name, lambda *a, **k: True)
    tk.messagebox = messagebox

    sys.modules["tkinter"] = tk
    sys.modules["tkinter.ttk"] = ttk
    sys.modules["tkinter.messagebox"] = messagebox

    pil = types.ModuleType("PIL")
    image = types.ModuleType("PIL.Image")
    image.LANCZOS = 1
    image.Image = object
    pil.Image = image
    pil.ImageTk = types.ModuleType("PIL.ImageTk")
    pil.ImageTk.PhotoImage = object
    sys.modules["PIL"] = pil
    sys.modules["PIL.Image"] = image
    sys.modules["PIL.ImageTk"] = pil.ImageTk


_install_stubs()
klfm = importlib.import_module("king_legacy_macro")


class FakeKey:
    def __init__(self, name):
        self.name = name


class FakeKeyCode:
    def __init__(self, char):
        self.char = char


class FakePkb:
    KeyCode = FakeKeyCode
    FakeKeyCode.from_char = staticmethod(lambda char: FakeKeyCode(char))

    class Key:
        f1 = FakeKey("f1")
        esc = FakeKey("esc")
        cmd = FakeKey("cmd")


class SanitiserTests(unittest.TestCase):
    def test_hotkeys_are_lowercased(self):
        out = klfm._sanitise_hotkeys({"start_stop": "B", "exit": "F3"})
        self.assertEqual(out["start_stop"], "b")
        self.assertEqual(out["exit"], "f3")
        self.assertEqual(out["change_area"], "f2")  # default preserved

    def test_bad_hotkeys_fall_back(self):
        self.assertEqual(klfm._sanitise_hotkeys("nope"), klfm.DEFAULT_HOTKEYS)

    def test_box_roundtrip(self):
        box = {"x": 1, "y": 2, "width": 3, "height": 4}
        self.assertEqual(klfm._sanitise_box(box, {}), box)

    def test_box_rejects_zero_size(self):
        box = {"x": 1, "y": 2, "width": 0, "height": 4}
        self.assertEqual(klfm._sanitise_box(box, {"x": 9}), {"x": 9})

    def test_box_rejects_garbage(self):
        self.assertEqual(klfm._sanitise_box({"x": "a"}, {"y": 1}), {"y": 1})


class KeyMappingTests(unittest.TestCase):
    def test_modifier_aliases(self):
        self.assertEqual(
            klfm.key_name_from_pynput(FakePkb, FakeKey("ctrl_l")), "ctrl"
        )
        self.assertEqual(
            klfm.key_name_from_pynput(FakePkb, FakeKey("shift_r")), "shift"
        )

    def test_char_lowercased(self):
        self.assertEqual(
            klfm.key_name_from_pynput(FakePkb, FakeKeyCode("Q")), "q"
        )

    def test_name_to_key(self):
        self.assertIs(klfm.pynput_key_from_name(FakePkb, "f1"), FakePkb.Key.f1)
        self.assertEqual(klfm.pynput_key_from_name(FakePkb, "b").char, "b")
        self.assertIsNone(klfm.pynput_key_from_name(FakePkb, "not-a-key"))


class LogSafetyTests(unittest.TestCase):
    """Regression test for the v1.0.0 crash: PyInstaller windowed builds have
    sys.stdout/sys.stderr set to None, so log() must never call print() on a
    missing stream."""

    def test_log_survives_none_streams(self):
        with mock.patch.object(sys, "stdout", None), mock.patch.object(
            sys, "stderr", None
        ):
            klfm.log("this must not raise")

    def test_log_writes_to_stream_when_available(self):
        buf = io.StringIO()
        with mock.patch.object(sys, "stdout", buf):
            klfm.log("hello")
        self.assertIn("hello", buf.getvalue())


class MacosTisPatchTests(unittest.TestCase):
    """pynput's darwin backend calls Carbon TIS APIs from its listener thread,
    which macOS 26+ forbids (SIGTRAP). The patch must compute the keycode
    context on the main thread once and serve the cached value afterwards."""

    def test_patch_precomputes_once_and_serves_cache(self):
        import contextlib

        calls = {"n": 0}

        @contextlib.contextmanager
        def real_keycode_context():
            calls["n"] += 1
            yield ("KEYBOARD_TYPE", "LAYOUT_DATA")

        util_darwin = types.ModuleType("pynput._util.darwin")
        util_darwin.keycode_context = real_keycode_context
        kbd_darwin = types.ModuleType("pynput.keyboard._darwin")
        kbd_darwin.keycode_context = real_keycode_context

        util_pkg = types.ModuleType("pynput._util")
        util_pkg.darwin = util_darwin
        kbd_pkg = types.ModuleType("pynput.keyboard")
        kbd_pkg._darwin = kbd_darwin

        modules = {
            "pynput._util": util_pkg,
            "pynput._util.darwin": util_darwin,
            "pynput.keyboard": kbd_pkg,
            "pynput.keyboard._darwin": kbd_darwin,
        }
        with mock.patch.object(klfm, "log"), mock.patch.dict(sys.modules, modules):
            klfm._patch_pynput_macos_tis()

        # The TIS round-trip happened exactly once (on the "main" thread).
        self.assertEqual(calls["n"], 1)
        # Both namespaces now serve the cached context without new TIS calls.
        with kbd_darwin.keycode_context() as ctx:
            self.assertEqual(ctx, ("KEYBOARD_TYPE", "LAYOUT_DATA"))
        with util_darwin.keycode_context() as ctx:
            self.assertEqual(ctx, ("KEYBOARD_TYPE", "LAYOUT_DATA"))
        self.assertEqual(calls["n"], 1)


class TkKeyMappingTests(unittest.TestCase):
    def test_function_keys(self):
        self.assertEqual(klfm.tk_keysym_to_name("F1"), "f1")
        self.assertEqual(klfm.tk_keysym_to_name("F12"), "f12")

    def test_letters(self):
        self.assertEqual(klfm.tk_keysym_to_name("b"), "b")
        self.assertEqual(klfm.tk_keysym_to_name("B"), "b")

    def test_aliases(self):
        self.assertEqual(klfm.tk_keysym_to_name("Return"), "enter")
        self.assertEqual(klfm.tk_keysym_to_name("Escape"), "esc")
        self.assertEqual(klfm.tk_keysym_to_name("Control_L"), "ctrl")
        self.assertEqual(klfm.tk_keysym_to_name("Prior"), "page_up")

    def test_unknown(self):
        self.assertIsNone(klfm.tk_keysym_to_name("SomeMultiCharKeysym"))


class PermissionFormattingTests(unittest.TestCase):
    def test_lists_missing(self):
        status = {
            "accessibility": True,
            "input_monitoring": False,
            "screen_recording": False,
        }
        lines, missing = klfm.permission_lines(status)
        self.assertEqual(len(lines), 3)
        self.assertEqual(missing, ["Input Monitoring", "Screen Recording"])
        self.assertTrue(any("✔" in line for line in lines))

    def test_empty_status(self):
        lines, missing = klfm.permission_lines({})
        self.assertEqual(lines, [])
        self.assertEqual(missing, [])


class VersionTests(unittest.TestCase):
    def test_version_tuple(self):
        self.assertEqual(klfm.version_tuple("v1.0.3"), (1, 0, 3))
        self.assertEqual(klfm.version_tuple("1.10.0"), (1, 10, 0))
        self.assertGreater(
            klfm.version_tuple("v1.0.10"), klfm.version_tuple("1.0.9")
        )
        self.assertEqual(klfm.version_tuple("v1.0.4-beta"), (1, 0, 4))

    def test_modifier_hotkeys_are_rejected(self):
        out = klfm._sanitise_hotkeys(
            {"start_stop": "cmd", "change_area": "B", "exit": "shift"}
        )
        self.assertEqual(out["start_stop"], "f1")  # default restored
        self.assertEqual(out["change_area"], "b")
        self.assertEqual(out["exit"], "f3")


if __name__ == "__main__":
    unittest.main()
