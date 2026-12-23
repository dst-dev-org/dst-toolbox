"""Feed krane only verified file snapshots. Reconstruct exact sprite canvases where possible."""

from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

from ...errors import Problem, limit
from .. import backend, texture
from ..animation.manifest import FACINGS
from ..files import read_bytes
from ..inspection import read_binary, read_zip
from ..symbols import project
from ..validation import validate
from .source import MAX_SCML, check_tree, name, number, parse, require, resize_canvas

SUFFIXES = {mask: "_" + label for label, mask in FACINGS.items()}


def load(options):
    raw = read_bytes(Path(options.file))
    payloads = {}
    warnings = []
    if raw.startswith(b"ANIM"):
        _, anim = read_binary(raw, True, warnings, "anim")
        data = {"kind": "anim", "anim": anim}
        payloads["anim.bin"] = raw
    else:
        data = read_zip(raw, True, warnings, payloads=payloads)
    if options.build:
        if data["kind"] != "anim" or set(payloads) != {"anim.bin"}:
            raise Problem("unexpected_build", "--build 只适用于纯动作输入", status=2)
        other = {}
        combined = read_zip(read_bytes(Path(options.build)), True, warnings, payloads=other)
        if combined["kind"] != "build":
            raise Problem("expected_build", "需要含纹理的纯 Build ZIP", status=2)
        combined.update(kind="combined", anim=data["anim"])
        data = combined
        payloads.update(other)
    validate(data, warnings)
    if "anim" not in data:
        raise Problem("missing_anim", "纯 Build 请用 assets build unpack", status=2)
    build = data["build"]
    if set(payloads) != {"build.bin", "anim.bin", *build["pages"]}:
        raise Problem("unsupported_members", "存在额外成员，无法保证保留", status=2)
    check_paths(data)
    return data, payloads, warnings


def check_paths(data):
    build, anim = data["build"], data["anim"]
    name(build["name"])
    limit(len(build["pages"]), 16, "build_pages")
    total = 0
    for page in build["pages"]:
        require(name(page).endswith(".tex"), "unsafe_path")
        top = data["textures"][page]["mips"][0]
        texture.check_size((top["width"], top["height"]))
        total += top["width"] * top["height"]
    limit(total, 32 * 1024 * 1024, "page_pixels")
    limit(build["frame_count"], 256, "scml_images")
    pixels = 0
    for symbol in build["symbols"]:
        if symbol["name"] is None:
            raise Problem("unresolved_names", "没有可靠的 Symbol 名称", status=2)
        name(symbol["name"])
        require(symbol["frames"], "empty_symbol")
        for f in symbol["frames"]:
            w, h = f["w"], f["h"]
            if not w.is_integer() or not h.is_integer() or min(w, h) <= 0 or f["vertex_count"] == 0:
                raise Problem("unsupported_mesh", "无法恢复空网格或非整数画布", status=2)
            limit(max(w, h), 2048, "symbol_side")
            pixels += int(w * h)
            limit(pixels, project.MAX_PIXELS, "symbol_pixels")
    seen = set()
    for action in anim["animations"]:
        if action["bank"] is None:
            raise Problem("unresolved_names", "没有可靠的 Bank 名称", status=2)
        key = name(action["bank"]), name(action["name"] + SUFFIXES.get(action["facing"], ""))
        require(key not in seen, "duplicate_animation")
        seen.add(key)
        if not action["frames"] or not 1 <= action["fps"] <= 1000:
            raise Problem("unsupported_timing", "动画为空或帧率无法按毫秒表示", status=2)
        limit(action["frame_count"] * 1000 / action["fps"], 60000, "length_ms")
    for text in anim["names"].values():
        name(text)


def expanded_records(build, pages):
    """Legacy exporters could record SCML dimensions but write larger PNG rectangles."""
    working = dict(build, symbols=deepcopy(build["symbols"]))
    for _, frame in project.frames(working["symbols"]):
        start = frame["vertex_start"]
        vertices = build["vertices"][start : start + frame["vertex_count"]]
        for axis, (center, size) in enumerate((("x", "w"), ("y", "h"))):
            origin = frame[center] - frame[size] / 2
            edge = max(v[axis] for v in vertices) - origin
            # Keep the original top-left and only extend the far edge. describe() rechecks
            # the integer grid, UV translation, page bounds, overlaps and pixel budgets.
            extra = max(0, round(edge) - frame[size])
            frame[center] += extra / 2
            frame[size] += extra
    return project.describe(working, pages)


def decoded_frames(data, payloads, stage, binary, timeout, warnings=None):
    build = data["build"]
    pages = [data["textures"][p]["mips"][0] for p in build["pages"]]
    try:
        records = project.describe(build, pages)
    except Problem as exc:
        if (
            warnings is None
            or exc.code != "unsupported_mesh"
            or exc.context.get("reason") != "out_of_bounds"
        ):
            raise
        records = expanded_records(build, pages)
        warnings.append("canvas_expanded")
    images = []
    for i, page in enumerate(build["pages"]):
        work = stage / f"decode{i}"
        work.mkdir()
        images.append(texture.decode(payloads[page], data["textures"][page], work, binary, timeout))
    return {(key, f["framenum"]): project.restore(f, images) for key, f in project.frames(records)}


def align_40fps(clip, keys, count):
    """Undo krane ceil(t*1000) drift only when the ordinals prove a 25 ms grid."""
    if len(keys) != count + 1 or abs(number(clip, "length") - 25 * count) > 1:
        return
    times = {}
    for i, key in enumerate(keys):
        time = key.get("time", "")
        if not time.isdecimal() or len(time) > 8 or abs(int(time) - 25 * i) > 1:
            return
        times[time] = str(i * 25)
    clip.set("length", str(25 * count))
    for key in clip.findall(".//key"):
        if key.get("time") in times:
            key.set("time", times[key.get("time")])


def restore_layers(root, anim):
    """Recover names only if every occurrence of a krane timeline identifies the same layer."""
    actions = {(a["bank"], a["name"] + SUFFIXES.get(a["facing"], "")): a for a in anim["animations"]}
    for entity in root.findall("entity"):
        for clip in entity.findall("animation"):
            action = actions.get((entity.get("name"), clip.get("name")))
            if not action:
                continue
            labels = defaultdict(set)
            keys = clip.findall("mainline/key")
            if action["fps"] == 40:
                align_40fps(clip, keys, action["frame_count"])
            if len(keys) < action["frame_count"]:
                continue
            for key, frame in zip(keys, action["frames"]):
                refs = key.findall("object_ref")
                if len(refs) != len(frame["elements"]):
                    labels.clear()
                    break
                for ref, item in zip(refs, frame["elements"]):
                    layer = anim["names"].get(item["layer_id"])
                    if ref.get("name") != anim["names"].get(item["symbol_id"]):
                        layer = None
                    labels[ref.get("timeline")].add(layer)
            for timeline in clip.findall("timeline"):
                choices = labels[timeline.get("id")]
                if len(choices) == 1 and None not in choices:
                    timeline.set("name", next(iter(choices)))


def extract(stage, edit, data, payloads, images, binary, timeout):
    tool = backend.resolve(binary.parent, "krane")
    inputs, output = stage / "input", stage / "native"
    inputs.mkdir()
    output.mkdir()
    for filename, raw in payloads.items():
        (inputs / filename).write_bytes(raw)
    args = ["--check-animation-fidelity", "input/build.bin", "input/anim.bin", "native"]
    status = backend.invoke(tool, stage, args, timeout)
    if status:
        raise Problem("krane_failed", "krane 无法导出该工程", status=2, native_exit=status)
    build = data["build"]
    filename = build["name"] + ".scml"
    expected = {}
    for symbol in build["symbols"]:
        label = symbol["name"]
        for f in symbol["frames"]:
            num = f["framenum"]
            expected[f"{label}/{label}-{num}.png"] = (symbol["id"], num)
    check_outputs(output, filename, expected)
    if edit.exists() or edit.is_symlink():
        raise Problem("stage_conflict", "krane 写入了指定输出以外的工程目录")
    edit.mkdir()
    root = parse(read_bytes(output / filename, MAX_SCML), "spriter_data")
    check_tree(root)
    restore_layers(root, data["anim"])
    # Flatten the checked symbol subdirectories. Avoid native clipping of transparent margins.
    for node in root.findall("folder/file"):
        rel = node.get("name")
        require(rel in expected, "image_mismatch")
        identity = expected.pop(rel)
        img = texture.png_image(read_bytes(output / rel))
        if images is not None:
            img = images[identity]
            declared = number(node, "width"), number(node, "height")
            if img.size != declared:
                require(min(declared) > 0, "size_mismatch")
                resize_canvas(node, declared, img.size)
        basename = Path(rel).name
        texture.save_verified(img, edit / basename)
        node.set("name", basename)
    require(not expected, "image_mismatch")
    path = edit / filename
    with path.open("xb") as stream:
        ET.ElementTree(root).write(stream, encoding="utf-8", xml_declaration=True)
    return path


def check_outputs(folder, filename, images):
    # No traversal of links, and no acceptance of a successful exit with missing artifacts.
    if folder.is_symlink() or not folder.is_dir():
        raise Problem("unsafe_path", "后端输出目录异常")
    expected = {filename, *images}
    directories = {Path(n).parent.name for n in images}
    actual = set()
    for path in folder.iterdir():
        if path.is_symlink():
            raise Problem("unsafe_path", "后端创建了链接")
        paths = [path]
        if path.is_dir():
            require(path.name in directories, "unexpected_output")
            paths = path.iterdir()
        for child in paths:
            require(
                not child.is_symlink() and child.is_file() and child.stat().st_nlink == 1, "unsafe_path"
            )
            actual.add(child.relative_to(folder).as_posix())
    if actual != expected:
        raise Problem("backend_output_missing", "krane 输出文件集合不符", status=2)
