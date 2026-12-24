"""Klei Atlas XML, bottom-left UV coordinates and top-left half-open pixel boxes."""

import math
from pathlib import Path
from xml.etree import ElementTree as ET

from ...errors import Problem, limit
from ..files import flat_name, is_link, read_bytes
from ..inspection import read_binary

OFFSETS = {"klei-half": 0.5, "edges": 0.0}
EPSILON_PX = 0.01
MAX_ELEMENTS = 512
UV_KEYS = ("u1", "v1", "u2", "v2")


def xml_reader():
    try:
        from defusedxml.ElementTree import fromstring
    except ImportError:
        raise Problem(
            "missing_defusedxml", "图集 XML 需要 defusedxml", status=2, available=False
        ) from None
    return fromstring


def parse(raw):
    try:
        root = xml_reader()(raw, forbid_dtd=True)
    except (ET.ParseError, ValueError, LookupError, UnicodeError):
        raise Problem("invalid_xml", "无法解析 XML，禁止 DTD 和实体声明") from None
    if root.tag != "Atlas" or sorted(n.tag for n in root) != ["Elements", "Texture"]:
        raise Problem("invalid_atlas", "需要一个 Texture 和一个 Elements 节点")
    texture = root.find("Texture")
    filename = texture.get("filename")
    if len(texture) or not flat_name(filename).endswith(".tex"):
        raise Problem("invalid_texture_name", "Texture 应指向同目录的 TEX")
    elements = root.find("Elements")
    limit(len(elements), MAX_ELEMENTS, "atlas_elements")
    if not len(elements):
        raise Problem("empty_atlas", "图集中没有元素")
    items = []
    seen = set()
    for index, node in enumerate(elements):
        if node.tag != "Element" or len(node):
            raise Problem("invalid_element", "Element 节点结构错误", element=index)
        name = node.get("name")
        key = flat_name(name)
        if key in seen:
            raise Problem("duplicate_element", "图集元素重名", element=index)
        seen.add(key)
        try:
            uv = [float(node.attrib[k]) for k in UV_KEYS]
        except (KeyError, ValueError, OverflowError):
            raise Problem("invalid_uv", "缺少有效 UV", element=index) from None
        if not all(math.isfinite(v) and 0 <= v <= 1 for v in uv) or uv[0] > uv[2] or uv[1] > uv[3]:
            raise Problem("invalid_uv", "UV 非有限、越界或反向", element=index)
        items.append({"name": name, "uv": uv})
    return filename, items


def to_uv(box, width, height, policy):
    x, y, right, bottom = box
    d = OFFSETS[policy]
    return [(x + d) / width, 1 - (bottom - d) / height, (right - d) / width, 1 - (y + d) / height]


def write(path, filename, dimensions, entries, policy):
    root = ET.Element("Atlas")
    ET.SubElement(root, "Texture", filename=filename)
    elements = ET.SubElement(root, "Elements")
    for item in entries:
        uv = to_uv(item["box"], *dimensions, policy)
        ET.SubElement(elements, "Element", name=item["name"], **dict(zip(UV_KEYS, map(str, uv))))
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def candidate(items, width, height, policy):
    d = OFFSETS[policy]
    boxes = []
    residual = 0.0
    valid = True
    for item in items:
        u1, v1, u2, v2 = item["uv"]
        box = [
            round(u1 * width - d),
            round((1 - v2) * height - d),
            round(u2 * width + d),
            round((1 - v1) * height + d),
        ]
        x, y, right, bottom = box
        fits = 0 <= x < right <= width and 0 <= y < bottom <= height
        valid = valid and fits
        projected = to_uv(box, width, height, policy)
        error = max(
            abs(a - b) * scale
            for a, b, scale in zip(projected, item["uv"], (width, height, width, height))
        )
        residual = max(residual, error)
        boxes.append({"box": box, "size": [right - x, bottom - y], "residual_px": error, "valid": fits})
    return {"valid": valid, "max_residual_px": residual, "boxes": boxes}


def preview(path):
    """Use the exact bytes inspected here again when decoding a page."""
    return preview_parsed(path, *parse(read_bytes(path, 1024 * 1024)))


def preview_parsed(path, filename, items):
    data = {
        "kind": "atlas",
        "container": "xml",
        "texture": filename,
        "elements": items,
        "detected_policy": "uncertain",
        "candidates": {},
        "tolerance_px": EPSILON_PX,
        "checks": ["xml"],
        "not_checked": ["pixels"],
    }
    page = path.with_name(filename)
    if not page.exists() and not is_link(page):
        return data, ["missing_texture", "uv_policy_unknown"], None
    raw_tex = read_bytes(page)
    warnings = []
    _, info = read_binary(raw_tex, False, warnings, "ktex")
    if warnings:
        return data, [*warnings, "uv_policy_unknown"], raw_tex
    width, height = info["mips"][0]["width"], info["mips"][0]["height"]
    data.update(width=width, height=height, format=info["format"], mip_count=info["mip_count"])
    data["checks"].append("texture_header")
    candidates = {policy: candidate(items, width, height, policy) for policy in OFFSETS}
    if not any(c["valid"] for c in candidates.values()):
        raise Problem("invalid_box", "所有 UV 策略均产生空框或越界框")
    data["candidates"] = candidates
    matches = [p for p, c in candidates.items() if c["valid"] and c["max_residual_px"] <= EPSILON_PX]
    if len(matches) == 1:
        data["detected_policy"] = matches[0]
    else:
        warnings.append("uv_policy_unknown")
    return data, warnings, raw_tex


def inspect(filename):
    data, warnings, _ = preview(Path(filename))
    return data, warnings
