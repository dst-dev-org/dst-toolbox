"""Render a selected animation on a fixed, action-wide canvas."""

from math import ceil, floor
from pathlib import Path

from PIL import Image

from ...errors import Problem, limit
from .. import texture
from ..files import publish, staging
from ..symbols import bounds, project
from . import exports, overlay, sources


def select_action(anim, options):
    matches = [
        action for action in anim["animations"]
        if action["bank"] == options.bank and action["name"] == options.animation
        and options.facing in action["directions"]
    ]
    if not matches:
        raise Problem("animation_not_found", "未找到指定 Bank、动作和方向，请先检查 assets inspect", status=2)
    if len(matches) > 1:
        raise Problem("ambiguous_animation", "多条动作符合指定方向", status=2, matches=len(matches))
    action = matches[0]
    if not 0 <= (options.frame or 0) < action["frame_count"]:
        raise Problem("frame_out_of_range", "播放帧号越界", status=2, frame_count=action["frame_count"])
    return action


def pixel_box(elements, index):
    left, top, right, bottom = bounds.edges(elements, index)
    return floor(left), floor(top), ceil(right), ceil(bottom)


def visible_items(action):
    return (item for frame in action["frames"] for item in frame["elements"] if bounds.visible(item))


def canvas_box(action, index):
    # The stored ANIM box can be padded or stale after reskinning.
    elements = list(visible_items(action))
    if not elements:
        if any(frame["elements"] for frame in action["frames"]):
            return 0, 0, (1, 1)
        raise Problem("empty_animation", "整个动作没有可定位的图层", status=2)
    left, top, right, bottom = pixel_box(elements, index)
    limit(max(map(abs, (left, top, right, bottom))), 1 << 24, "canvas_coordinate")
    size = right - left, bottom - top
    if min(size) <= 0:
        raise Problem("singular_transform", "动作变换后画布宽度或高度为零", status=2)
    texture.check_size(size)
    return left, top, size


def transform(image, frame, matrix, box):
    # Pillow maps destination pixels back to source pixels. Undo translation
    # in world coordinates, invert the linear part, then add the source pivot.
    left, top, right, bottom = box
    a, b, c, d, tx, ty = matrix
    det = a * d - b * c
    if abs(det) < 1e-10:
        raise Problem("singular_transform", "图层变换不可稳定求逆", status=2)
    x, y = left - tx, top - ty
    px, py = frame["pivot_px"]
    inverse = (d / det, -c / det, (d * x - c * y) / det + px,
               -b / det, a / det, (a * y - b * x) / det + py)
    # Avoid a lossy premultiply cycle for pixel-aligned translations and flips.
    # Integer shears can still put pixel centers between two samples.
    exact = (
        abs(det) == 1 and abs(a) + abs(b) + abs(c) + abs(d) == 2
        and all(v.is_integer() for v in inverse)
    )
    method = Image.Resampling.NEAREST if exact else Image.Resampling.BILINEAR
    return image.transform((right - left, bottom - top), Image.Transform.AFFINE, inverse, method)


def compose(elements, scene, canvas):
    index, pages = scene.index, scene.pages
    left, top, size = canvas
    result = Image.new("RGBA", size)
    sprites = {}
    scene.work_pixels += size[0] * size[1]
    limit(scene.work_pixels, 256 * 1024 * 1024, "render_pixels")
    # ANIM is front first for equal depths. Composite back to front.
    for item in reversed(sorted(elements, key=lambda e: e["z"])):
        if not bounds.visible(item):
            if "zero_scale_layer" not in scene.warnings:
                scene.warnings.append("zero_scale_layer")
            continue
        frame = index.resolve(item)
        box = pixel_box([item], index)
        scene.work_pixels += (box[2] - box[0]) * (box[3] - box[1]) + int(frame["w"] * frame["h"])
        limit(scene.work_pixels, 256 * 1024 * 1024, "render_pixels")
        key = item["symbol_id"], frame["framenum"]
        if key not in sprites:
            sprites[key] = project.restore(frame, pages[item["symbol_id"]])
        layer = transform(sprites[key], frame, item["matrix"], box)
        result.alpha_composite(layer, (box[0] - left, box[1] - top))
    return result


def overview(stage, scene):
    tiles = []
    actions = scene.anim["animations"]
    if not actions:
        raise Problem("empty_animation", "没有可预览的轨道", status=2)

    def images():
        for i, action in enumerate(actions):
            n = next((n for n, frame in enumerate(action["frames"])
                      if any(map(bounds.visible, frame["elements"]))), None)
            tiles.append({"bank": action["bank"], "animation": action["name"],
                          "facing": action["facing"], "frame": n})
            label = action["name"].encode("ascii", "replace").decode()
            if n is None:
                if "empty_track" not in scene.warnings:
                    scene.warnings.append("empty_track")
                tile = Image.new("RGBA", (1, 1))
            else:
                tile = compose(action["frames"][n]["elements"], scene, canvas_box(action, scene.index))
            yield tile, f"{i}  {label}"

    path = stage / "overview.png"
    return path, {"kind": "overview", "format": "PNG", "tiles": tiles,
                  **exports.sheet(path, images(), len(actions))}


def render_animation(options, binary):
    target = Path(options.out)
    mode = exports.output_mode(options, target)
    selection = options.bank, options.animation, options.facing
    all_tracks = options.sheet and not any(selection)
    if not all_tracks and not all(selection):
        raise Problem("invalid_arguments", "请同时指定 --bank、--animation 和 --facing", status=2)
    debug = overlay.enabled(options)
    if debug and mode != "frame":
        raise Problem("invalid_arguments", "调试标记需要 --frame", status=2)
    with staging(target) as stage:
        scene = sources.load(options.file, options.build, options.override, stage, binary, options.timeout)
        if all_tracks:
            path, report = overview(stage, scene)
        else:
            action = select_action(scene.anim, options)
            canvas = canvas_box(action, scene.index)
            if debug:
                canvas = overlay.expand(canvas, action, options)
            w, h = canvas[2]
            count = action["frame_count"]
            report = {
                "kind": mode, "format": "GIF" if mode == "gif" else "PNG", "width": w, "height": h,
                "origin_px": [-canvas[0], -canvas[1]], "bank": action["bank"], "animation": action["name"],
                "facing": options.facing, "frame_count": count, "fps": action["fps"],
            }
            if mode == "frame":
                numbers = [options.frame]
                report.update(frame=options.frame, element_count=len(action["frames"][options.frame]["elements"]))
            elif mode == "sheet":
                numbers = list(range(count)) if count <= 16 else [round(i * (count - 1) / 15) for i in range(16)]
            else:
                limit(count, 2048, "output_frames")
                numbers = range(count)
            limit(w * h * len(numbers), 64 * 1024 * 1024, "output_pixels")

            def image_at(i):
                frame = action["frames"][i]
                image = compose(frame["elements"], scene, canvas)
                if debug:
                    report.update(overlay.annotate(image, canvas, frame, scene, options))
                return image

            path = exports.write_track(stage, mode, action, numbers, image_at, report, scene.warnings)
        report["sources"] = scene.sources
        return report, publish(path, target), scene.warnings
