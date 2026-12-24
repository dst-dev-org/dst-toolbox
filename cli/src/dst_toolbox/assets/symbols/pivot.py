"""Shared top-left pixel pivots for BILD creation, rebuilds and in-place edits."""

import struct

from .mesh import EPSILON

# At this magnitude even a 2048px sprite has at most 1/128px rounding error.
MAX_PIVOT = 1 << 17


def valid_pivot(values):
    return (isinstance(values, list) and len(values) == 2
            and all(type(v) in (int, float) and -MAX_PIVOT <= v <= MAX_PIVOT for v in values))


def axis_center(length, pivot):
    """Quantize at the coarsest spacing used by the center and its vertices."""
    center = length / 2 - pivot
    edge = length if center > 0 else 0
    distance = edge - pivot
    if abs(distance) < 2**14:
        return center
    (stored,) = struct.unpack("<f", struct.pack("<f", distance))
    return stored + (length / 2 - edge)


def centers(w, h, px, py, warnings):
    x, y = axis_center(w, px), axis_center(h, py)
    if max(abs(w / 2 - x - px), abs(h / 2 - y - py)) > EPSILON and "pivot_rounded" not in warnings:
        warnings.append("pivot_rounded")
    return x, y
