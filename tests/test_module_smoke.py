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


if __name__ == "__main__":
    unittest.main()
