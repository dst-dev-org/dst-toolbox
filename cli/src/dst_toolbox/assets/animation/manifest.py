"""M4 authoring input. Only named PNG files next to the manifest can supply pixels."""

import json
import re
import struct
from dataclasses import dataclass

from ...errors import Problem, limit
from .. import texture
from ..anim import DIRECTIONS
from ..atlas.manifest import unique_fields
from ..files import flat_name, is_link, read_bytes
from ..reader import strhash
from ..symbols import project
from ..symbols.mesh import EPSILON

FACINGS = {name: 1 << i for i, name in enumerate(DIRECTIONS)}
FACINGS.update({"side": 5, "upside": 48, "downside": 192, "45s": 240, "90s": 15})
MAX_TICKS = 25000  # M1 permits 50,000 frame + element + event records in detailed mode.


@dataclass
class Action:
    name: str
    facing: int
    fps: int
    frames: list[tuple[int, int]]  # one (symbol ID, BILD frame number) per playback tick


def fields(record, required, optional=()):
    if (
        not isinstance(record, dict)
        or not required <= record.keys()
        or record.keys() - required - set(optional)
    ):
        raise Problem("invalid_manifest", "清单字段缺失或包含未支持的字段", expected=sorted(required))


def items(value, field):
    if not isinstance(value, list) or not value:
        raise Problem("invalid_manifest", "需要非空数组", field=field)
    return value


def identifier(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise Problem("invalid_name", "名称限 1–128 个 ASCII 字母、数字、下划线或连字符", field=field)
    return value


def integer(value, field, minimum):
    if type(value) is not int or value < minimum:
        raise Problem("invalid_manifest", "字段需要指定范围内的整数", field=field, minimum=minimum)
    return value


def read_image(source, folder, images):
    fields(source, {"image", "pivot_px"})
    path = source["image"]
    normalized = flat_name(path)
    if not normalized.endswith(".png"):
        raise Problem("invalid_png", "图片文件名应以 .png 结尾")
    if not project.valid_pivot(source["pivot_px"]):
        raise Problem("invalid_pivot", "pivot_px 需要两个有效像素坐标")
    if normalized not in images:
        images[normalized] = (path, texture.png_image(read_bytes(folder / path)))
    filename, image = images[normalized]
    if filename != path:
        raise Problem("duplicate_image", "同一图片名的大小写或 Unicode 拼写不一致")
    return image


def axis_center(length, pivot):
    """Round once at the coarsest float32 spacing shared by the center and all vertices."""
    center = length / 2 - pivot
    edge = length if center > 0 else 0
    distance = edge - pivot
    if abs(distance) < 2**14:
        return center  # float32 rounding is below the mesh tolerance here
    (stored,) = struct.unpack("<f", struct.pack("<f", distance))
    return stored + (length / 2 - edge)


def read_symbols(doc, folder):
    build = {"name": identifier(doc["build"], "build"), "symbols": [], "names": {}}
    entries = {}
    images = {}
    pixels = 0
    rounded = False
    for i, symbol in enumerate(items(doc["symbols"], "symbols")):
        fields(symbol, {"name", "frames"})
        name = identifier(symbol["name"], "symbol")
        key = strhash(name)
        if key in build["names"]:
            raise Problem("duplicate_symbol", "Symbol 名或 ID 冲突", symbol=i, symbol_id=key)
        build["names"][key] = name
        frames = []
        sources = items(symbol["frames"], "frames")
        limit(len(entries) + len(sources), project.MAX_FRAMES, "build_frames")
        for n, source in enumerate(sources):
            try:
                image = read_image(source, folder, images)
                w, h = image.size
                limit(max(w, h), 2048, "symbol_side")
                pixels += w * h
                limit(pixels, project.MAX_PIXELS, "symbol_pixels")
            except Problem as exc:
                exc.context.update(symbol=i, frame=n)
                raise
            px, py = source["pivot_px"]
            x, y = axis_center(w, px), axis_center(h, py)
            if max(abs(w / 2 - x - px), abs(h / 2 - y - py)) > EPSILON:
                rounded = True
            frames.append({"framenum": n, "duration": 1, "w": w, "h": h, "x": x, "y": y})
            entries[key, n] = {"name": f"s{key:08x}_f{n}.png", "image": image}
        build["symbols"].append({"name": name, "id": key, "frames": frames})
    return build, entries, ["pivot_rounded"] if rounded else []


def expand_frames(steps, symbols, previous_ticks):
    frames = []
    for j, step in enumerate(items(steps, "frames")):
        try:
            fields(step, {"symbol", "frame", "duration_ticks"})
            symbol = symbols.get(identifier(step["symbol"], "symbol"))
            if symbol is None:
                raise Problem("missing_symbol", "引用的 Symbol 未声明")
            n = integer(step["frame"], "frame", 0)
            if n >= len(symbol["frames"]):
                raise Problem("missing_frame", "引用的 Symbol 帧不存在")
            count = integer(step["duration_ticks"], "duration_ticks", 1)
            if count > MAX_TICKS - previous_ticks - len(frames):
                raise Problem(
                    "limit_exceeded",
                    "播放帧总数超限",
                    status=2,
                    field="animation_ticks",
                    maximum=MAX_TICKS,
                )
            frames.extend([(symbol["id"], n)] * count)
        except Problem as exc:
            exc.context.update(step=j)
            raise
    return frames


def read_actions(doc, build):
    if "bank" not in doc and "animations" not in doc:
        return None, []
    bank = identifier(doc.get("bank"), "bank")
    symbols = {s["name"]: s for s in build["symbols"]}
    sources = items(doc.get("animations"), "animations")
    limit(len(sources), 8192, "animations")
    actions = []
    masks = {}
    total = 0
    for i, source in enumerate(sources):
        try:
            fields(source, {"name", "fps", "frames"}, {"facing"})
            name = identifier(source["name"], "animation")
            facing = source.get("facing")
            if "facing" in source and (not isinstance(facing, str) or facing not in FACINGS):
                raise Problem("invalid_facing", "未知方向", field="facing")
            mask = FACINGS.get(facing, 255)
            used = masks.get(name.lower(), 0)
            if used & mask:
                raise Problem("overlapping_facing", "同名动作的方向重复或重叠")
            masks[name.lower()] = used | mask
            fps = integer(source["fps"], "fps", 1)
            if fps > 2**24:
                raise Problem("invalid_manifest", "fps 超出 float32 连续整数范围", field="fps")
            frames = expand_frames(source["frames"], symbols, total)
            total += len(frames)
            actions.append(Action(name, mask, fps, frames))
        except Problem as exc:
            exc.context.update(animation=i)
            raise
    return bank, actions


def load(path):
    if is_link(path.parent):
        raise Problem("unsafe_path", "工程目录不能是链接")
    try:
        doc = json.loads(read_bytes(path, 1024 * 1024).decode("utf-8"), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise Problem("invalid_manifest", "需要 UTF-8 JSON 创作清单") from None
    fields(doc, {"build", "symbols"}, {"bank", "animations"})
    build, entries, warnings = read_symbols(doc, path.parent)
    bank, actions = read_actions(doc, build)
    return build, entries, bank, actions, warnings
