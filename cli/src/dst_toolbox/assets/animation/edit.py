"""Edit sampled tracks and shared Build pivots without resampling or repacking TEX."""

import math
from pathlib import Path

from ...errors import Problem
from .. import records
from ..anim import DIRECTIONS
from ..files import publish, staging
from ..symbols import bounds
from ..symbols.edit import load
from ..validation import FrameIndex


def invalid(message):
    raise Problem("invalid_edit", message, status=2)


def number(value):
    try:
        result = float(value)
    except (ValueError, OverflowError):
        invalid("需要有效数值")
    if not math.isfinite(result) or abs(result) > 1 << 24:
        invalid("数值非有限或超出坐标范围")
    return result


def change_pivot(build, args):
    name, x, y = args
    x, y = number(x), number(y)
    ids = [n["id"] for n in build["names"] or [] if n["name"] == name]
    symbols = [s for s in build["symbols"] if s["id"] in ids]
    if len(symbols) != 1 or not symbols[0]["frames"]:
        invalid("无法唯一确定带帧的 Symbol")
    selected = symbols[0]
    # Mesh coordinates and frame centers share the same origin. A shared vertex
    # range cannot be translated in place without affecting another frame.
    taken = set()
    for symbol in build["symbols"]:
        for frame in symbol["frames"]:
            start = frame["vertex_start"]
            vertices = range(start, start + frame["vertex_count"])
            if not taken.isdisjoint(vertices):
                invalid("枢轴编辑不支持帧之间共享顶点")
            taken.update(vertices)
            if symbol is not selected:
                continue
            cx, cy = frame["w"] / 2 - x, frame["h"] / 2 - y
            dx, dy = cx - frame["x"], cy - frame["y"]
            for i in vertices:
                u, v, *tail = build["vertices"][i]
                build["vertices"][i] = [u + dx, v + dy, *tail]
            frame.update(x=cx, y=cy)
    return selected["id"]


def choose(doc, options):
    if not options.animation:
        invalid("编辑轨道需要 --animation")
    names = {n["id"]: n["name"] for n in doc["names"] or []}
    matches = [a for a in doc["animations"] if a["name"] == options.animation
               and (options.bank is None or names.get(a["bank_id"]) == options.bank)
               and (not options.facing or a["facing"] & (1 << DIRECTIONS.index(options.facing)))]
    if len(matches) != 1:
        invalid("需要唯一轨道，请检查 Bank、动作和方向")
    track = matches[0]
    if options.rename is not None:
        name = options.rename
        if not name.strip() or not name.isprintable():
            invalid("新动作名不能为空或含控制字符")
        if any(a is not track and a["bank_id"] == track["bank_id"] and a["name"] == name
               and a["facing"] & track["facing"] for a in doc["animations"]):
            invalid("新名称与现有动作方向冲突")
        track["name"] = name
    if options.fps is not None:
        if not 0.01 <= number(options.fps) <= 1000:
            invalid("fps 取 0.01 至 1000")
        track["fps"] = options.fps
    hidden = set(options.hide_layer)
    if hidden:
        layers = {names.get(e["layer_id"]) for f in track["frames"] for e in f["elements"]}
        if hidden - layers:
            invalid("所选动作不存在指定图层")
    return track, {k for k, v in names.items() if v in hidden}


def update_tracks(doc, build, options, pivot):
    transform = options.translate is not None or options.scale is not None or options.hide_layer
    if transform or options.rename is not None or options.fps is not None:
        selected, hidden = choose(doc, options)
    elif options.animation or options.bank or options.facing or pivot is None:
        invalid("缺少轨道编辑操作，单独改枢轴时不接受轨道筛选")
    else:
        selected, hidden = None, set()
    scale = number(options.scale) if options.scale is not None else 1
    if not 0.001 <= scale <= 1000:
        invalid("缩放倍率取 0.001 至 1000")
    dx, dy = map(number, options.translate or (0, 0))
    index = FrameIndex(build)
    count = 0
    for track in doc["animations"]:
        for frame in track["frames"]:
            items = frame["elements"]
            affected = pivot is not None and any(e["symbol_id"] == pivot for e in items)
            if track is selected and transform:
                original_count = len(items)
                items[:] = [e for e in items if e["layer_id"] not in hidden]
                affected |= len(items) != original_count
                if items and (scale != 1 or dx or dy):
                    for e in items:
                        a, b, c, d, x, y = e["matrix"]
                        e["matrix"] = [scale * a, scale * b, scale * c, scale * d,
                                       scale * x + dx, scale * y + dy]
                    affected = True
            if affected:
                frame["bounds"] = bounds.padded(bounds.extent(items, index)) if items else [0] * 4
                count += 1
    return count


def run(options):
    target = Path(options.out)
    if target.suffix.lower() != ".zip":
        invalid("需要新的 ZIP 目标")
    warnings = []
    with staging(target) as stage:
        build, parts = load(Path(options.file), warnings)
        pivot = None
        if options.pivot:
            build = records.decode(parts["build.bin"], "build", warnings)
            pivot = change_pivot(build, options.pivot)
            parts["build.bin"] = records.encode(build)
            build = records.decode(parts["build.bin"], "build", warnings)
        count = 0
        if "anim.bin" in parts:
            doc = records.decode(parts["anim.bin"], "anim", warnings)
            count = update_tracks(doc, build, options, pivot)
            parts["anim.bin"] = records.encode(doc)
        elif not options.pivot or any(v is not None for v in (options.animation, options.bank,
                options.facing, options.scale, options.translate, options.fps, options.rename)) or options.hide_layer:
            invalid("纯 Build 仅可编辑枢轴")
        path = stage / "edited.zip"
        records.checked_zip(path, parts, warnings)
        data = {"kind": "anim_edit", "bounds_updated": count, "pivot_symbol_id": pivot,
                "texture_reencoded": False}
        return data, publish(path, target), list(dict.fromkeys(warnings))
