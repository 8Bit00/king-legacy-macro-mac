# -*- coding: utf-8 -*-
"""Behavioural tests for the fishing loop, using fake screen/mouse drivers.

These exercise the state machine that decides when to hold the mouse button,
without Tk, a display, or input permissions.
"""

import contextlib
import io
import os
import queue
import sys
import types
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# Reuse the tkinter/PIL stubs from the smoke test.
from test_module_smoke import klfm  # noqa: E402


class FakeInput:
    def __init__(self):
        self.events = []
        self._down = False

    @property
    def is_down(self):
        return self._down

    def press(self):
        if not self._down:
            self._down = True
            self.events.append("press")

    def release(self):
        if self._down:
            self._down = False
            self.events.append("release")


def frame(line_x=None, bar=None, width=200, height=39):
    """Build an mss-like BGRA frame.

    line_x: column of the pure-white fishing line, or None.
    bar: (left, right) columns of the white bar on the bottom row, or None.
    """
    img = np.zeros((height, width, 4), dtype=np.uint8)
    if line_x is not None:
        img[0, line_x] = (255, 255, 255, 255)
    if bar is not None:
        left, right = bar
        img[-1, left : right + 1] = (255, 255, 255, 255)
    return img


def make_app():
    app = klfm.MacroGUI.__new__(klfm.MacroGUI)
    app.is_running = True
    app._input = FakeInput()
    app._events = queue.Queue()
    app.fish_box = {"x": 0, "y": 0, "width": 200, "height": 39}
    app._cast_rod = types.MethodType(klfm.MacroGUI._cast_rod, app)
    return app


def run_loop(app, frames):
    """Feed frames to main_loop, stopping once the script is exhausted."""
    script = list(frames)
    state = {"i": 0}

    class FakeCapture:
        def __init__(self):
            pass

        def grab(self, box):
            if state["i"] >= len(script):
                app.is_running = False
                return script[-1]
            img = script[state["i"]]
            state["i"] += 1
            return img

        def close(self):
            pass

    token = object()
    app._run_token = token
    with mock.patch.object(klfm, "ScreenCapture", FakeCapture), mock.patch.object(
        klfm.time, "sleep", lambda _s: None
    ):
        with contextlib.redirect_stdout(io.StringIO()):
            app.main_loop(token)
    return app._input.events


class LoopTests(unittest.TestCase):
    def test_calibrates_and_holds_until_bar_passes_line(self):
        app = make_app()
        events = run_loop(
            app,
            [
                frame(line_x=50, bar=(20, 40)),  # bar_x = 0 + 40 - 10 = 30 < 50
                frame(line_x=50, bar=(20, 70)),  # bar_x = 60 >= 50
            ],
        )
        # Cast (press+release), then press while behind, release once ahead.
        self.assertEqual(events, ["press", "release", "press", "release"])

    def test_no_bar_keeps_button_released(self):
        app = make_app()
        events = run_loop(app, [frame(line_x=50, bar=None)])
        self.assertEqual(events, ["press", "release"])

    def test_bar_disappearing_triggers_recast(self):
        app = make_app()
        with mock.patch.object(klfm, "CATCH_BAR_LOST_TIMEOUT", 0.0):
            events = run_loop(
                app,
                [
                    frame(line_x=50, bar=(20, 40)),  # hold
                    frame(line_x=50, bar=None),      # bar gone -> caught
                ],
            )
        # cast, hold, release + recast
        self.assertEqual(
            events, ["press", "release", "press", "release", "press", "release"]
        )

    def test_line_and_bar_use_the_same_coordinate_space(self):
        """Regression: line_x must be absolute (box x + offset), like bar_x.

        v1.0.4 compared a relative line_x with an absolute bar_x, so bar_x was
        always larger and the macro never pressed the button.
        """
        app = make_app()
        app.fish_box = {"x": 100, "y": 0, "width": 200, "height": 39}
        events = run_loop(app, [frame(line_x=50, bar=(20, 40))])
        # line = 100 + 50 = 150; bar centre = 100 + 40 - 10 = 130 -> hold.
        self.assertEqual(events, ["press", "release", "press", "release"])

    def test_no_bar_since_cast_recasts(self):
        """No bar after a cast means the cast did not take: re-cast promptly
        instead of waiting 20s for the line timeout."""
        app = make_app()
        with mock.patch.object(klfm, "RECAST_IF_NO_BAR", 0.0):
            events = run_loop(app, [frame(line_x=50, bar=None)])
        # The harness replays the last frame once, so a second recast may occur.
        self.assertGreaterEqual(len(events), 4)
        self.assertEqual(events[:4], ["press", "release", "press", "release"])

    def test_bar_without_line_does_not_hold(self):
        app = make_app()
        events = run_loop(app, [frame(line_x=None, bar=(20, 40))])
        self.assertEqual(events, ["press", "release"])

    def test_stop_flag_releases_button(self):
        app = make_app()
        run_loop(app, [frame(line_x=50, bar=(20, 40))])
        self.assertFalse(app._input._down)


if __name__ == "__main__":
    unittest.main()
