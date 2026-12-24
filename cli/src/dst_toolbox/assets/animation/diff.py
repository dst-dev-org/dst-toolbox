"""Compare exact member content, animation structure and visible world-space pixels."""

import json
from itertools import zip_longest
from pathlib import Path

from PIL import Image, ImageChops

from ...errors import Problem, limit
from .. import texture
from ..files import publish, staging
from . import sources
from .render import canvas_box, compose, visible_items


def tracks(scene):
    result = {}
    for action in scene.anim["animations"]:
        key = action["bank_id"], action["name"], action["facing"]
        if key in result:
            raise Problem("ambiguous_animation", "存在重复的 Bank、动作和方向组合", status=2)
        result[key] = action
    return result


def union_canvas(pair, scenes):
    boxes = [canvas_box(track, scene.index) for track, scene in zip(pair, scenes)
             if track and any(visible_items(track))]
    if not boxes:
        return 0, 0, (1, 1)
    left = min(x for x, _, _ in boxes)
    top = min(y for _, y, _ in boxes)
    size = (max(x + w for x, _, (w, _) in boxes) - left,
            max(y + h for _, y, (_, h) in boxes) - top)
    texture.check_size(size)
    return left, top, size


def fields(before, after):
    if before is None or after is None:
        return ["added" if before is None else "removed"]
    changes = [k for k in ("events", "bounds") if before[k] != after[k]]
    a, b = before["elements"], after["elements"]
    if len(a) != len(b):
        changes.append("element_count")
    for key in ("symbol_id", "frame", "layer_id", "matrix", "z"):
        if any(x[key] != y[key] for x, y in zip(a, b)):
            changes.append(key)
    return changes


def pixel_delta(a, b):
    # Hidden RGB is ignored. Both light and dark backgrounds reveal alpha changes.
    delta = ImageChops.difference(a.getchannel("A"), b.getchannel("A"))
    for background in ("black", "white"):
        bg = Image.new("RGBA", a.size, background)
        diff = ImageChops.difference(Image.alpha_composite(bg, a), Image.alpha_composite(bg, b))
        for channel in "RGB":
            delta = ImageChops.lighter(delta, diff.getchannel(channel))
    return delta


def compare(scenes, folder):
    old, new = scenes
    left, right = map(tracks, scenes)
    keys = sorted(left.keys() | right.keys())
    limit(len(keys), 256, "diff_tracks")
    members = sorted(k for k in old.members.keys() | new.members.keys()
                     if old.members.get(k) != new.members.get(k))
    report = {"kind": "diff", "equal": not members, "changed_members": members,
              "anim_preserved": "anim.bin" not in members, "compared_frames": 0,
              "changed_pixels": 0, "first_difference": None, "tracks": []}
    maxima = report["max_abs_delta"] = {"matrix": 0, "bounds": 0}
    total = 0
    for t, key in enumerate(keys):
        pair = left.get(key), right.get(key)
        a, b = pair
        canvas = union_canvas(pair, scenes)
        frames = [action["frames"] if action else [] for action in pair]
        count = max(map(len, frames))
        total += count * canvas[2][0] * canvas[2][1]
        limit(total, 64 * 1024 * 1024, "diff_pixels")
        limit(report["compared_frames"] + count, 2048, "diff_frames")
        changes = []
        if not a or not b:
            changes.append("added" if not a else "removed")
        else:
            changes.extend(k for k in ("fps", "frame_count", "bank") if a[k] != b[k])
        entry = {"bank_id": key[0], "bank": (a or b)["bank"], "animation": key[1], "facing": key[2],
                 "changes": changes, "frame_counts": list(map(len, frames)),
                 "fps": [action["fps"] if action else None for action in pair],
                 "origin_px": [-canvas[0], -canvas[1]], "differences": []}
        report["tracks"].append(entry)
        if not count and changes and report["first_difference"] is None:
            report["first_difference"] = {"track": t, "frame": None, "changes": changes, "changed_pixels": 0}
        for n, items in enumerate(zip_longest(*frames)):
            changed = fields(*items)
            first, second = items
            if first and second:
                if "bounds" in changed:
                    maxima["bounds"] = max(maxima["bounds"], max_delta(first["bounds"], second["bounds"]))
                if "matrix" in changed:
                    for x, y in zip(first["elements"], second["elements"]):
                        maxima["matrix"] = max(maxima["matrix"], max_delta(x["matrix"], y["matrix"]))
            one, two = [compose(frame["elements"] if frame else [], scene, canvas)
                        for scene, frame in zip(scenes, items)]
            delta = pixel_delta(one, two)
            pixels = delta.width * delta.height - delta.histogram()[0]
            report["compared_frames"] += 1
            report["changed_pixels"] += pixels
            if not n:
                changed.extend(c for c in changes if c in ("fps", "bank"))
            if not changed and not pixels:
                continue
            detail = {"frame": n, "changes": changed, "changed_pixels": pixels}
            if pixels:
                changed.append("pixels")
                detail.update(image=f"diff-{t:03}-{n:04}.png", max_delta=delta.getextrema()[1],
                              pixel_box=list(delta.getbbox()))
                mask = Image.new("RGBA", delta.size, "#ff405c")
                mask.putalpha(delta.point(lambda value: 255 if value else 0))
                texture.save_verified(mask, folder / detail["image"])
            entry["differences"].append(detail)
            if report["first_difference"] is None:
                report["first_difference"] = {"track": t, **detail}
    if old.anim["names"] != new.anim["names"]:
        report["names_changed"] = True
        if report["first_difference"] is None:
            report["first_difference"] = {"track": None, "frame": None, "changes": ["names"], "changed_pixels": 0}
    return report


def max_delta(left, right):
    return max(abs(a - b) for a, b in zip(left, right))


def run(options, binary):
    target = Path(options.out)
    with staging(target) as stage:
        scenes = []
        for i, path in enumerate((options.file, options.other)):
            work = stage / str(i)
            work.mkdir()
            scenes.append(sources.load(path, [], [], work, binary, options.timeout))
        folder = stage / "diff"
        folder.mkdir()
        report = compare(scenes, folder)
        raw = json.dumps(report, ensure_ascii=False, allow_nan=False).encode()
        limit(len(raw), 4 * 1024 * 1024, "diff_report")
        (folder / "report.json").write_bytes(raw + b"\n")
        notes = list(dict.fromkeys(w for scene in scenes for w in scene.warnings))
        return report, publish(folder, target), notes
