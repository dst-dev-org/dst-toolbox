"""Invert Klei AddVertsToVB only where an exact pixel copy is justified."""

from ...errors import Problem, limit

EPSILON = 0.001


def unsupported(reason):
    raise Problem("unsupported_mesh", "无法确认一比一矩形网格", status=2, reason=reason)


def pixel(n):
    if abs(n - round(n)) > EPSILON:
        unsupported("fractional_pixel")
    return round(n)


def quad(vertices, frame, sizes):
    page = int(vertices[0][5])
    width, height = sizes[page]
    x0, y0 = frame["x"] - frame["w"] / 2, frame["y"] - frame["h"] / 2
    points = []
    translations = set()
    for x, y, z, u, v, index in vertices:
        if index != page or z != 0:
            unsupported("mixed_page_or_depth")
        px, py = pixel(x - x0), pixel(y - y0)
        sx, sy = pixel(u * width), pixel((1 - v) * height)
        points.append((px, py))
        translations.add((sx - px, sy - py))
    if len(translations) != 1:
        unsupported("rotated_mirrored_or_scaled")

    first, second = set(points[:3]), set(points[3:])
    xs, ys = zip(*points)
    l, t, r, b = min(xs), min(ys), max(xs), max(ys)
    if (
        l >= r
        or t >= b
        or first | second != {(l, t), (l, b), (r, t), (r, b)}
        or len(first) != 3
        or len(second) != 3
    ):
        unsupported("not_rectangle")
    (ax, ay), (bx, by) = first & second
    if ax == bx or ay == by:
        unsupported("shared_edge_not_diagonal")
    dx, dy = translations.pop()
    if not (
        0 <= l < r <= frame["w"]
        and 0 <= t < b <= frame["h"]
        and 0 <= l + dx < r + dx <= width
        and 0 <= t + dy < b + dy <= height
    ):
        unsupported("out_of_bounds")
    return {"page": page, "source": [l + dx, t + dy, r + dx, b + dy], "box": [l, t, r, b]}


def rectangles(frame, vertices, sizes):
    start, count = frame["vertex_start"], frame["vertex_count"]
    if not count:
        unsupported("empty_mesh")
    limit(count // 6, 4096, "frame_quads")
    regions = [quad(vertices[i : i + 6], frame, sizes) for i in range(start, start + count, 6)]
    # A source pixel may be shared across frames. Within one canvas, no last-writer wins.
    active = []
    for left, top, right, bottom in sorted(region["box"] for region in regions):
        active = [item for item in active if item[0] > left]
        if any(top < b and t < bottom for _, t, b in active):
            unsupported("overlapping_regions")
        active.append((right, top, bottom))
    return regions


def vertices_for(frame, box, page, size, regions):
    """Klei triangle order. UVs are edges, without the static XML half-pixel offset."""
    x0, y0 = frame["x"] - frame["w"] / 2, frame["y"] - frame["h"] / 2
    for l, t, r, b in regions:
        for x, y in ((l, t), (r, t), (l, b), (r, t), (r, b), (l, b)):
            yield (x0 + x, y0 + y, 0, (box[0] + x) / size[0], 1 - (box[1] + y) / size[1], page)
