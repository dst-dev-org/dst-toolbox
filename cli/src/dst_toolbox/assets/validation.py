"""Cross-record checks. A frame must belong to exactly one declared interval."""

from bisect import bisect_right

from ..errors import Problem


class FrameIndex:
    """Resolve only exact half-open BILD intervals. Parsing already ruled out overlaps."""

    def __init__(self, build):
        self.frames = {
            s["id"]: sorted(s["frames"], key=lambda f: f["framenum"]) for s in build["symbols"]
        }

    def resolve(self, item, **where):
        key, number = item["symbol_id"], item["frame"]
        where.update(symbol_id=key, build_frame=number)
        if key not in self.frames:
            raise Problem("missing_symbol", "Build 缺少引用的 Symbol", **where)
        frames = self.frames[key]
        pos = bisect_right(frames, number, key=lambda f: f["framenum"]) - 1
        if pos < 0 or number >= frames[pos]["framenum"] + frames[pos]["duration"]:
            raise Problem("missing_frame", "引用未落入任何 Symbol 帧区间", **where)
        return frames[pos]


def check_references(anim, build):
    index = FrameIndex(build)
    for a, action in enumerate(anim["animations"]):
        for f, frame in enumerate(action["frames"]):
            for i, item in enumerate(frame["elements"]):
                index.resolve(item, animation=a, frame=f, element=i)


def validate(data, warnings):
    kind = data["kind"]
    if kind in ("legacy_xml", "zip"):
        raise Problem("unsupported_package", "该 ZIP 只支持分类", status=2)
    for warning in warnings:
        if warning.startswith("unsupported_"):
            raise Problem(warning, "仅能确认文件头，无法完整校验", status=2)
    checks = ["structure"]
    if "anim" in data:
        if "build" not in data:
            raise Problem("missing_build", "请用 --build 指定配套 Build", status=2)
        check_references(data["anim"], data["build"])
        checks.append("symbol_frames")
    if "missing_texture" in warnings:
        raise Problem(
            "missing_texture", "Build 包缺少声明的纹理页", status=2, pages=data["missing_pages"]
        )
    if "build" in data and "external_textures_unchecked" not in warnings:
        checks.append("texture_pages")
    data["checks"] = checks
