# -*- coding: utf-8 -*-
"""Unit tests for the pure pixel-detection helpers.

Run with:  python -m unittest discover -s tests -v
"""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from klfm_vision import find_bar_bounds, find_line_x, is_white_with_tolerance


def blank(height=4, width=10):
    """Black BGRA frame like mss returns."""
    return np.zeros((height, width, 4), dtype=np.uint8)


class LineDetectionTests(unittest.TestCase):
    def test_empty_frame_has_no_line(self):
        self.assertIsNone(find_line_x(blank()))

    def test_finds_single_white_pixel(self):
        img = blank()
        img[2, 5] = (255, 255, 255, 255)
        self.assertEqual(find_line_x(img), 5)

    def test_scan_order_is_row_major(self):
        img = blank(height=6, width=10)
        img[4, 1] = (255, 255, 255, 255)  # lower row, further left
        img[1, 8] = (255, 255, 255, 255)  # upper row, further right
        self.assertEqual(find_line_x(img), 8)

    def test_near_white_counts_as_line(self):
        img = blank()
        img[0, 2] = (254, 253, 252, 255)
        self.assertEqual(find_line_x(img), 2)

    def test_dark_gray_is_not_a_line(self):
        img = blank()
        img[0, 0] = (240, 255, 255, 255)
        self.assertIsNone(find_line_x(img))


class BarDetectionTests(unittest.TestCase):
    def test_no_bar(self):
        self.assertEqual(find_bar_bounds(blank()), (None, None))

    def test_span(self):
        img = blank(height=4, width=20)
        img[-1, 10:21] = (255, 255, 255, 255)
        self.assertEqual(find_bar_bounds(img), (10, 19))

    def test_bar_a_few_rows_up_is_found(self):
        img = blank(height=8, width=20)
        img[-3, 4:12] = (255, 255, 255, 255)
        self.assertEqual(find_bar_bounds(img), (4, 11))

    def test_rows_above_the_strip_are_ignored(self):
        img = blank(height=10, width=20)
        img[-7, 4:12] = (255, 255, 255, 255)
        self.assertEqual(find_bar_bounds(img), (None, None))

    def test_tolerance_accepts_near_white(self):
        img = blank(height=4, width=20)
        img[-1, 3] = (253, 255, 252, 255)
        img[-1, 9] = (255, 255, 255, 255)
        self.assertEqual(find_bar_bounds(img), (3, 9))

    def test_tolerance_rejects_too_dark(self):
        img = blank(height=4, width=20)
        img[-1, 3] = (250, 255, 255, 255)
        self.assertEqual(find_bar_bounds(img), (None, None))

    def test_single_pixel_in_strip_still_counts(self):
        img = blank(height=4, width=20)
        img[2, 15] = (255, 255, 255, 255)
        self.assertEqual(find_bar_bounds(img), (15, 15))


class WhiteTests(unittest.TestCase):
    def test_tolerance(self):
        self.assertTrue(is_white_with_tolerance(253, 255, 252))
        self.assertFalse(is_white_with_tolerance(250, 255, 255))


if __name__ == "__main__":
    unittest.main()
