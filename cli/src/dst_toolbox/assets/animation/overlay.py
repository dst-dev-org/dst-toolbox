"""Read-only annotations in animation world coordinates."""

from math import ceil, floor

from PIL import ImageDraw

from ...errors import Problem, limit
from .. import texture
from ..symbols import bounds

COLORS = ("#ffcb4d", "#e580fa", "#81ceff", "#ff8759", "#b0f066")


def enabled(options):
    return options.show_bounds or options.show_pivots or options.show_layers


def corners(box):
    x, y, w, h = box
    if w < 0 or h < 0:
        raise Problem("invalid_bounds", "包围盒宽高不能为负")
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def expand(canvas, action, options):
    left, top, (w, h) = canvas
    right, bottom = left + w, top + h
    frame = action["frames"][options.frame]
    if options.show_bounds:
        x, y, r, b = corners(frame["bounds"])
        left, top, right, bottom = min(left, x), min(top, y), max(right, r), max(bottom, b)
    if options.show_pivots:
        for item in filter(bounds.visible, frame["elements"]):
            x, y = item["matrix"][4:]
            left, top, right, bottom = min(left, x), min(top, y), max(right, x), max(bottom, y)
    left, top = floor(left) - 8, floor(top) - 8
    size = ceil(right) + 9 - left, ceil(bottom) + 9 - top
    texture.check_size(size)
    return left, top, size


def annotate(image, canvas, frame, scene, options):
    left, top, _ = canvas
    elements = list(filter(bounds.visible, frame["elements"]))
    info = {}
    draw = ImageDraw.Draw(image)

    def outline(box, color):
        x, y, r, b = corners(box)
        if r > x and b > y:
            draw.rectangle((floor(x) - left, floor(y) - top, ceil(r) - left - 1,
                            ceil(b) - top - 1), outline=color)

    if options.show_bounds:
        computed = bounds.extent(elements, scene.index) if elements else None
        info.update(stored_bounds=frame["bounds"], computed_bounds=computed)
        outline(frame["bounds"], "#ff5577")
        if computed:
            outline(computed, "#36f3c1")
    if options.show_layers or options.show_pivots:
        limit(len(elements), 256, "overlay_layers")
        layers = []
        names = scene.anim["names"]
        for i, element in enumerate(frame["elements"]):
            if not bounds.visible(element):
                continue
            x, y = element["matrix"][4:]
            color = COLORS[i % len(COLORS)]
            layer = names.get(element["layer_id"])
            layers.append({"index": i, "layer": layer, "layer_id": element["layer_id"],
                           "symbol_id": element["symbol_id"], "pivot": [x, y], "z": element["z"]})
            if options.show_layers:
                box = bounds.extent([element], scene.index)
                outline(box, color)
                u, v, _, _ = corners(box)
                label = (layer or str(element["layer_id"]))[:22].encode("ascii", "replace").decode()
                draw.text((u - left + 2, v - top + 1), f"{i} {label}", fill=color,
                          stroke_width=1, stroke_fill="#151923")
            if options.show_pivots:
                u, v = x - left, y - top
                draw.line((u - 5, v, u + 5, v), fill=color)
                draw.line((u, v - 5, u, v + 5), fill=color)
        info["layers"] = layers
    return info
