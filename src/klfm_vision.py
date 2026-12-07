# -*- coding: utf-8 -*-
"""Pixel-detection helpers for the King Legacy fishing macro.

These are deliberately dependency-free apart from numpy so they can be
unit-tested on a headless machine (no Tk, no screen-capture permissions).

mss returns BGRA frames, so channel 2 is red.
"""

from __future__ import annotations

import numpy as np


def is_white_with_tolerance(r, g, b, tolerance: int = 3) -> bool:
    """Check if a pixel is white within a tolerance."""
    return (
        abs(int(r) - 255) <= tolerance
        and abs(int(g) - 255) <= tolerance
        and abs(int(b) - 255) <= tolerance
    )


def find_line_x(img: np.ndarray):
    """Column of the first pure-white pixel, scanning rows then columns.

    The original Windows macro required an exact (255, 255, 255) pixel for the
    fishing line, so the comparison is exact here too.
    """
    mask = (img[:, :, 0] == 255) & (img[:, :, 1] == 255) & (img[:, :, 2] == 255)
    _, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    return int(xs[0])


def find_bar_bounds(img: np.ndarray, tolerance: int = 3):
    """Left/right columns of the white-ish bar on the bottom row.

    Returns ``(None, None)`` when no bar pixel is present.
    """
    row = img[-1]
    near_white = (
        (np.abs(row[:, 0].astype(np.int16) - 255) <= tolerance)
        & (np.abs(row[:, 1].astype(np.int16) - 255) <= tolerance)
        & (np.abs(row[:, 2].astype(np.int16) - 255) <= tolerance)
    )
    cols = np.nonzero(near_white)[0]
    if cols.size == 0:
        return None, None
    return int(cols[0]), int(cols[-1])
