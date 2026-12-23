"""Port of Klei optimizeimage.GetImageRegions(image, 32). See licenses/Klei.txt."""

EMPTY, OPAQUE, MIXED = range(3)


def classify(alpha, box):
    low, high = alpha.crop(box).getextrema()
    if high == 0:
        return EMPTY
    return OPAQUE if low == 255 else MIXED


def split(alpha, box, kind):
    left, top, right, bottom = box
    w, h = right - left, bottom - top
    if kind != MIXED or min(w, h) <= 32:
        return [(kind, box)]
    x, y = left + w // 2, top + h // 2
    boxes = [(left, top, x, y), (x, top, right, y), (left, y, x, bottom), (x, y, right, bottom)]
    kinds = [classify(alpha, b) for b in boxes]
    if min(w // 2, h // 2) < 32 and all(k == MIXED for k in kinds):
        return [(MIXED, box)]
    leaves = []
    for child, k in zip(boxes, kinds):
        leaves.extend(split(alpha, child, k))
    if len(leaves) == 4 and all(k == MIXED for k, _ in leaves):
        return [(MIXED, box)]
    return leaves


def area(box):
    l, t, r, b = box
    return (r - l) * (b - t)


def merge(boxes):
    """Join same-span neighbors to a fixed point, in the upstream area-first order."""
    boxes.sort(key=area, reverse=True)
    while True:
        result = []
        for l, t, r, b in boxes:
            for i, (x, y, x2, y2) in enumerate(result):
                vertical = l == x and r == x2 and (t == y2 or b == y)
                horizontal = t == y and b == y2 and (l == x2 or r == x)
                if vertical or horizontal:
                    result.pop(i)
                    result.append((min(l, x), min(t, y), max(r, x2), max(b, y2)))
                    break
            else:
                result.append((l, t, r, b))
        if len(result) == len(boxes):
            return result
        boxes = result


def image_regions(image):
    alpha = image.getchannel("A")
    full = (0, 0, *image.size)
    leaves = split(alpha, full, classify(alpha, full))
    return [box for kind in (MIXED, OPAQUE) for box in merge([b for k, b in leaves if k == kind])]
