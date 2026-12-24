"""Compare transformed canvas extents against the original center/size ANIM box."""

from math import ceil

from ..validation import FrameIndex

TOLERANCE = 1.0  # integer extent rounding and float32 matrix noise, in pixels


def visible(item):
    # Only an exactly zero column encodes a collapsed axis. Keep other singular
    # matrices for the renderer to reject rather than silently dropping layers.
    a, b, c, d, _, _ = item["matrix"]
    return (a != 0 or b != 0) and (c != 0 or d != 0)


def edges(elements, index):
    points = []
    for item in elements:
        frame = index.resolve(item)
        a, b, c, d, tx, ty = item["matrix"]
        for sx in (-0.5, 0.5):
            for sy in (-0.5, 0.5):
                x, y = frame["x"] + sx * frame["w"], frame["y"] + sy * frame["h"]
                points.append((a * x + c * y + tx, b * x + d * y + ty))
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def extent(elements, index):
    left, top, right, bottom = edges(elements, index)
    return ((left + right) / 2, (top + bottom) / 2, right - left, bottom - top)


def largest_shift(elements, before, after):
    """Compare each transformed center even when a larger element hides its motion."""
    largest, index = -1, None
    for i, item in enumerate(elements):
        old, new = before.resolve(item), after.resolve(item)
        dx, dy = new["x"] - old["x"], new["y"] - old["y"]
        a, b, c, d, _, _ = item["matrix"]
        delta = max(abs(a * dx + c * dy), abs(b * dx + d * dy))
        if delta > largest:
            largest, index = delta, i
    return largest, index


def padded(box):
    x, y, w, h = box
    return [x, y, (ceil(w) * 11 + 9) // 10, (ceil(h) * 11 + 9) // 10]


def overflow(box, stored):
    """Positive excess on each side, so an old overflow cannot mask a new one."""
    return [max(0, sign * (box[i] - stored[i]) + (box[i + 2] - stored[i + 2]) / 2)
            for i in (0, 1) for sign in (-1, 1)]


def outside(box, stored):
    # Test actual coverage. Old tools sometimes used a different padding rule.
    return max(overflow(box, stored)) > TOLERANCE


def compare(anim, original, rebuilt):
    if anim is None:
        return {"status": "not_checked", "reason": "no_anim"}
    before, after = FrameIndex(original), FrameIndex(rebuilt)
    result = {
        "status": "checked",
        "checked_frames": 0,
        "empty_frames": 0,
        "preexisting_outside": 0,
        "new_outside": 0,
        "worsened_outside": 0,
        "changed_frames": 0,
        "padded_outside": 0,
        "examples": [],
    }
    for a, action in enumerate(anim["animations"]):
        for f, frame in enumerate(action["frames"]):
            elements = list(filter(visible, frame["elements"]))
            if not elements:
                result["empty_frames"] += 1
                continue
            result["checked_frames"] += 1
            old, new = (extent(elements, index) for index in (before, after))
            stored = frame["bounds"]
            result["preexisting_outside"] += int(outside(old, stored))
            result["padded_outside"] += int(outside(padded(new), stored))
            shift = max(abs(old[i] - new[i]) for i in (0, 1))
            element_shift, element = largest_shift(elements, before, after)
            excess = zip(overflow(old, stored), overflow(new, stored))
            worse = any(b > TOLERANCE and (a <= TOLERANCE or b - a > TOLERANCE) for a, b in excess)
            if worse:
                result["worsened_outside" if outside(old, stored) else "new_outside"] += 1
            if worse or max(shift, element_shift) > TOLERANCE:
                result["changed_frames"] += 1
                if len(result["examples"]) < 5:
                    result["examples"].append(
                        {
                            "animation": a,
                            "frame": f,
                            "stored": stored,
                            "old_padded": padded(old),
                            "new_padded": padded(new),
                            "center_delta_px": shift,
                            "element": element,
                            "element_delta_px": element_shift,
                            "outside": outside(new, stored),
                        }
                    )
    return result
