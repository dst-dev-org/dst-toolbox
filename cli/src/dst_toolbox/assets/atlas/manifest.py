"""Map flat PNG files to stable XML element names. Never follow external paths."""

import json

from ...errors import Problem, limit
from ..files import flat_name, is_link, read_bytes
from .xmlio import MAX_ELEMENTS, OFFSETS


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Problem("invalid_manifest", "清单中出现重复字段")
    return result


def load(path):
    try:
        data = json.loads(read_bytes(path, 1024 * 1024).decode("utf-8"), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise Problem("invalid_manifest", "图集清单不是有效的 UTF-8 JSON") from None
    if not isinstance(data, dict) or data.get("version") != 1:
        raise Problem("unsupported_manifest", "需要版本 1 的图集清单", status=2)
    entries = data.get("elements")
    policy = data.get("uv_policy")
    size = data.get("size")
    if (
        not isinstance(entries, list)
        or not entries
        or not isinstance(policy, str)
        or policy not in OFFSETS
        or not isinstance(size, list)
        or len(size) != 2
        or not all(type(v) is int and 0 < v <= 8192 for v in size)
    ):
        raise Problem("invalid_manifest", "清单缺少有效的尺寸、元素或 UV 策略")
    limit(len(entries), MAX_ELEMENTS, "atlas_elements")
    for index, item in enumerate(entries):
        box = item.get("box") if isinstance(item, dict) else None
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(type(v) is int for v in box)
            or not 0 <= box[0] < box[2] <= size[0]
            or not 0 <= box[1] < box[3] <= size[1]
        ):
            raise Problem("invalid_box", "清单像素框无效或越界", element=index)
    return entries, policy


def check_names(entries):
    names, files = set(), set()
    for index, item in enumerate(entries):
        key = flat_name(item.get("name"))
        filename = flat_name(item.get("file"))
        if not filename.endswith(".png"):
            raise Problem("invalid_manifest", "清单元素必须指向 PNG", element=index)
        if key in names or filename in files:
            raise Problem("duplicate_element", "元素名或文件名冲突", element=index)
        names.add(key)
        files.add(filename)


def sources(path):
    if is_link(path):
        raise Problem("unsafe_path", "图集输入不能是链接")
    directory = path if path.is_dir() else path.parent
    if path.is_dir():
        pngs = []
        for child in directory.iterdir():
            if is_link(child):
                raise Problem("unsafe_path", "图集目录不能包含链接")
            if child.suffix.lower() == ".png":
                pngs.append(child)
                limit(len(pngs), MAX_ELEMENTS, "atlas_elements")
    elif path.is_file() and path.suffix.lower() == ".png":
        pngs = [path]
    else:
        raise Problem("input_unavailable", "请传入 PNG 或平铺目录", status=2)
    manifest = directory / "atlas.json"
    policy = "klei-half"
    if path.is_dir() and manifest.exists():
        entries, policy = load(manifest)
        check_names(entries)
        expected = {item["file"] for item in entries}
        if expected != {p.name for p in pngs}:
            raise Problem("manifest_mismatch", "清单与实际 PNG 集合不匹配")
    else:
        if not pngs:
            raise Problem("empty_atlas", "没有可用的 PNG")
        entries = [{"name": p.stem + ".tex", "file": p.name} for p in pngs]
        check_names(entries)
    return directory, entries, policy


def extracted(items, boxes):
    entries = []
    for item, box in zip(items, boxes, strict=True):
        name = item["name"]
        stem = name[:-4] if name.lower().endswith((".tex", ".png")) else name
        entries.append({"name": name, "file": stem + ".png", "box": box["box"]})
    check_names(entries)
    return entries
