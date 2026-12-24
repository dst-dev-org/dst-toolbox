"""Deterministic area-first placement on a block-aligned grid and sprite-aware mips."""

from PIL import Image

from ...errors import Problem

MAX_SIDE = 2048


def align(n, grid):
    return (n + grid - 1) // grid * grid


def place(entries, side, grid):
    # Only a bottom edge can open new space. Check gaps in x order on each such row.
    occupied = []
    rows = {0}
    for item in entries:
        w, h = item["image"].size
        for y in sorted(rows):
            if y + h > side:
                return False
            x = 0
            for left, top, right, bottom in occupied:
                if bottom <= y or y + h <= top:
                    continue
                if x + w <= left:
                    break
                x = max(x, align(right, grid))
            if x + w <= side:
                box = [x, y, x + w, y + h]
                item["box"] = box
                occupied.append(box)
                occupied.sort()
                rows.add(align(y + h, grid))
                break
        else:
            return False
    return True


def arrange(entries, *, alignment=4):
    entries.sort(key=lambda e: (-e["image"].width * e["image"].height, e["name"]))
    area = sum(
        align(e["image"].width, alignment) * align(e["image"].height, alignment) for e in entries
    )
    side = 4
    while side <= MAX_SIDE:
        if side**2 >= area and place(entries, side, alignment):
            extent = [max(e["box"][i] for e in entries) for i in (2, 3)]
            return tuple(max(4, 1 << (edge - 1).bit_length()) for edge in extent)
        side *= 2
    raise Problem("atlas_too_large", "当前布局无法装入一张 2048×2048 图集", status=2)


def mip_chain(entries, dimensions, base_only):
    levels = []
    w, h = dimensions
    while True:
        scale = 1 << len(levels)
        # An integral origin leaves at least one distinct pixel per sprite. Once
        # origins fall between pixels, filter the previous page to avoid overwrites.
        if any(e["box"][0] % scale or e["box"][1] % scale for e in entries):
            canvas = levels[-1].resize((w, h), Image.Resampling.BOX)
        else:
            canvas = Image.new("RGBA", (w, h))
            for item in entries:
                source = item["image"]
                size = max(1, source.width // scale), max(1, source.height // scale)
                tile = source if scale == 1 else source.resize(size, Image.Resampling.LANCZOS)
                x, y = item["box"][:2]
                canvas.paste(tile, (x // scale, y // scale))
        levels.append(canvas)
        if base_only or w == h == 1:
            return levels
        w, h = max(1, w >> 1), max(1, h >> 1)
