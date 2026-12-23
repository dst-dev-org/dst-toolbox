"""BILD v6. Frame numbers are interval starts, not positions in an array."""

from ..errors import Problem, limit
from .paths import member_key


def read_frames(reader, symbol):
    count = reader.count("symbol_frames", 32, 100000)
    frames = []
    for _ in range(count):
        number, duration, x, y, w, h, start, size = reader.read("II4fII")
        if not duration or number + duration > 2**32:
            raise Problem("invalid_duration", "Symbol 帧区间无效", symbol_id=symbol, frame=number)
        if w < 0 or h < 0:
            raise Problem("invalid_dimensions", "Symbol 图像尺寸为负", symbol_id=symbol, frame=number)
        if size % 6:
            raise Problem("invalid_vertex_count", "顶点数不是 6 的倍数", symbol_id=symbol, frame=number)
        frames.append({"framenum": number, "duration": duration, "x": x, "y": y, "w": w, "h": h,
                       "vertex_start": start, "vertex_count": size})
    end = 0
    for frame in sorted(frames, key=lambda f: f["framenum"]):
        if frame["framenum"] < end:
            raise Problem("overlapping_frames", "Symbol 帧区间重叠", symbol_id=symbol,
                          frame=frame["framenum"])
        end = frame["framenum"] + frame["duration"]
    return frames


def parse(reader, details):
    version = reader.uint()
    if version != 6:
        reader.warnings.append("unsupported_build_version")
        return {"version": version}

    count, total = reader.read("II")
    reader.require(8 * count + 32 * total)
    limit(count, 32768, "symbols")
    limit(total, 100000, "build_frames")
    name = reader.string()
    pages = [reader.string() for _ in range(reader.count("pages", 4, 512))]
    if not pages:
        raise Problem("missing_atlas_table", "BILD 未声明任何纹理页")
    if len(set(map(member_key, pages))) != len(pages):
        raise Problem("duplicate_page", "纹理页名称冲突")
    ids = set()
    symbols = []
    actual = 0
    for _ in range(count):
        key = reader.uint()
        if key in ids:
            raise Problem("duplicate_symbol", "Symbol ID 重复", symbol_id=key)
        ids.add(key)
        frames = read_frames(reader, key)
        actual += len(frames)
        if actual > total:
            raise Problem("count_mismatch", "BILD 帧数超过头部声明")
        symbols.append({"id": key, "frame_count": len(frames), "frames": frames})
    if actual != total:
        raise Problem("count_mismatch", "BILD 帧数与记录不符")

    size = reader.count("vertices", 24, 1000000)
    if details:
        limit(size, 100000, "detail_vertices")
    for symbol in symbols:
        for frame in symbol["frames"]:
            if frame["vertex_start"] + frame["vertex_count"] > size:
                raise Problem("vertex_out_of_bounds", "帧的顶点区间越界",
                              symbol_id=symbol["id"], frame=frame["framenum"])
    vertices = []
    for index in range(size):
        vertex = reader.read("6f")
        u, v, page = vertex[3:]
        if not page.is_integer() or not 0 <= page < len(pages):
            raise Problem("invalid_page", "顶点纹理页不存在", vertex=index)
        if not (0 <= u <= 1 and 0 <= v <= 1):
            raise Problem("invalid_uv", "顶点 UV 越界", vertex=index)
        if details:
            vertices.append(vertex)
    names = reader.names(ids)
    for symbol in symbols:
        symbol["name"] = names.get(symbol["id"])
    result = {"version": version, "name": name, "pages": pages, "symbols": symbols,
              "symbol_count": count, "frame_count": total, "vertex_count": size}
    if details:
        result.update(vertices=vertices, names=names)
    return result
