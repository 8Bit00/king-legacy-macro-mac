# -*- coding: utf-8 -*-
"""Pixel-detection helpers for the King Legacy fishing macro.

These are deliberately dependency-free apart from numpy so they can be
unit-tested on a headless machine (no Tk, no screen-capture permissions).

mss returns BGRA frames, so channel 2 is red.
"""

from __future__ import annotations

import numpy as np

# The in-game line and bar are white; allow a little slack because macOS may
# resample or colour-manage the captured frame.
WHITE_THRESHOLD = 250


def is_white_with_tolerance(r, g, b, tolerance: int = 3) -> bool:
    """Check if a pixel is white within a tolerance."""
    return (
        abs(int(r) - 255) <= tolerance
        and abs(int(g) - 255) <= tolerance
        and abs(int(b) - 255) <= tolerance
    )


def find_line_x(img: np.ndarray, threshold: int = WHITE_THRESHOLD):
    """Column of the first white pixel, scanning rows then columns.

    Rows are scanned one at a time and scanning stops at the first hit, which
    keeps the common case (line near the top of the box) cheap.
    """
    for row in img:
        mask = (
            (row[:, 0] >= threshold)
            & (row[:, 1] >= threshold)
            & (row[:, 2] >= threshold)
        )
        xs = np.nonzero(mask)[0]
        if xs.size:
            return int(xs[0])
    return None


def find_bar_bounds(img: np.ndarray, tolerance: int = 3, rows_from_bottom: int = 5):
    """Left/right columns of the white-ish bar near the bottom of the capture.

    A few rows are inspected because the user's box may not cut the bar on its
    exact last row. The widest run found in that strip wins.

    Returns ``(None, None)`` when no bar pixel is present.
    """
    best = None
    height = img.shape[0]
    for y in range(max(0, height - rows_from_bottom), height):
        row = img[y]
        near_white = (
            (np.abs(row[:, 0].astype(np.int16) - 255) <= tolerance)
            & (np.abs(row[:, 1].astype(np.int16) - 255) <= tolerance)
            & (np.abs(row[:, 2].astype(np.int16) - 255) <= tolerance)
        )
        cols = np.nonzero(near_white)[0]
        if cols.size:
            span = int(cols[-1] - cols[0])
            if best is None or span > best[0]:
                best = (span, int(cols[0]), int(cols[-1]))
    if best is None:
        return None, None
    return best[1], best[2]
