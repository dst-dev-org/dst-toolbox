"""SCML to sampled XML to the same BILD and ANIM inputs used by M3/M4."""

import math
from pathlib import Path

from ...errors import Problem
from .. import backend
from ..animation.manifest import FACINGS
from ..animation.writer import encode_tracks, register
from ..files import is_link, read_bytes
from ..inspection import read_binary
from ..symbols import bounds, pivot
from ..validation import FrameIndex, check_references
from .source import name, number, parse, require, snapshot


def split_facing(label):
    stem, sep, suffix = label.rpartition("_")
    if sep and suffix in FACINGS:
        return name(stem), FACINGS[suffix]
    return label, 255


def values(node, attrs):
    try:
        result = [float(node.attrib[key]) for key in attrs]
    except (KeyError, ValueError):
        raise Problem("invalid_sample", "采样器输出缺少坐标") from None
    require(all(math.isfinite(v) and abs(v) <= 1e8 for v in result), "invalid_sample")
    return result


def build_xml(root, stem, images, warnings):
    require(root.get("name") == stem + ".scml", "build_name_mismatch")
    build = {"name": stem, "symbols": [], "names": {}}
    entries = {}
    for symbol in root.findall("Symbol"):
        label = name(symbol.get("name"))
        key = register(build["names"], label)
        frames = []
        for item in symbol.findall("Frame"):
            n = number(item, "framenum")
            image = item.get("image")
            require(image in images and n == len(frames), "image_mismatch")
            w, h = number(item, "w"), number(item, "h")
            require(images[image].size == (w, h), "size_mismatch")
            x, y = values(item, ("x", "y"))
            px, py = w / 2 - x, h / 2 - y
            require(pivot.valid_pivot([px, py]), "invalid_pivot")
            notes = []
            x, y = pivot.centers(w, h, px, py, notes)
            warnings.update(notes)
            frames.append(
                {"framenum": n, "duration": number(item, "duration"), "x": x, "y": y, "w": w, "h": h}
            )
            entries[key, n] = {"name": image + ".png", "image": images.pop(image)}
        build["symbols"].append({"id": key, "name": label, "frames": frames})
    require(not images, "image_mismatch")
    return build, entries


def elements_at(frame, live, aliases, names):
    seen = set()
    result = []
    for item in frame.findall("element"):
        alias = item.get("layername")
        require(alias in aliases and alias not in seen, "sample_elements")
        seen.add(alias)
        if alias not in live:
            continue
        expected = live[alias]
        require(
            item.get("name") == expected.symbol and number(item, "frame") == expected.frame,
            "sample_elements",
        )
        z, layer = expected.z, expected.layer
        key = register(names, name(item.get("name")))
        matrix = values(item, ("m_a", "m_b", "m_c", "m_d", "m_tx", "m_ty"))
        element = {
            "symbol_id": key,
            "layer_id": register(names, layer),
            "frame": number(item, "frame"),
            "matrix": matrix,
        }
        result.append((z, element))
    require(all(k in seen or v.may_hide for k, v in live.items()), "sample_elements")
    # SCML z_index grows toward the viewer. Klei writes the frontmost sprite first.
    return [item for z, item in sorted(result, key=lambda pair: -pair[0])]


def animation_xml(root, clips, build):
    tracks = []
    names = {}
    masks = {}
    index = FrameIndex(build)
    for clip in root.findall("anim"):
        bank, label = clip.get("root"), clip.get("name")
        require((bank, label) in clips, "animation_mismatch")
        length, layout, aliases = clips.pop((bank, label))
        action, mask = split_facing(label)
        bank_id = register(names, bank)
        identity = bank_id, action.lower()
        require(not masks.get(identity, 0) & mask, "overlapping_facing")
        masks[identity] = masks.get(identity, 0) | mask
        require(
            number(clip, "framerate") == 40 and number(clip, "numframes") == length // 25 * 25,
            "timing_mismatch",
        )
        frames = []
        cursor = 0
        for i, frame in enumerate(clip.findall("frame")):
            require(number(frame, "idx") == i * 25, "timing_mismatch")
            while cursor + 1 < len(layout) and layout[cursor + 1][0] <= i * 25:
                cursor += 1
            elements = elements_at(frame, layout[cursor][1], aliases, names)
            visible = list(filter(bounds.visible, elements))
            box = bounds.padded(bounds.extent(visible, index)) if visible else [0, 0, 0, 0]
            frames.append({"bounds": box, "elements": elements})
        require(len(frames) == length // 25, "timing_mismatch")
        tracks.append({"name": action, "facing": mask, "bank_id": bank_id, "fps": 40, "frames": frames})
    require(not clips, "animation_mismatch")
    return encode_tracks(tracks, names)


def sample(path, stage, binary, timeout, *, allow_resize=False, build_name=None):
    tool = backend.resolve(binary.parent, "klei-scml-stage")
    source, out = stage / "source", stage / "sampled"
    source.mkdir()
    out.mkdir()
    stem = name(path.stem if build_name is None else build_name)
    clips, images, paths, warnings = snapshot(path, source, stem, allow_resize)
    status = backend.invoke(
        tool,
        stage,
        ["--input", str(Path("source") / (stem + ".scml")), "--stage", "sampled"],
        timeout,
    )
    if status:
        raise Problem(
            "sampler_failed", "SCML 采样失败", status=1 if status == 1 else 2, native_exit=status
        )
    expected = {"build.xml", "animation.xml", "images.lst"}
    if (
        is_link(out)
        or {f.name for f in out.iterdir()} != expected
        or any(not f.is_file() or is_link(f) or f.stat().st_nlink != 1 for f in out.iterdir())
    ):
        raise Problem("backend_output_missing", "采样器输出不完整或含额外文件", status=2)
    try:
        listed = read_bytes(out / "images.lst").decode("utf8").splitlines()
    except UnicodeError:
        raise Problem("invalid_sample", "图片清单编码错误") from None
    require(len(listed) == len(paths) and set(listed) == paths, "image_mismatch")
    build, entries = build_xml(parse(read_bytes(out / "build.xml"), "Build"), stem, images, warnings)
    raw = animation_xml(parse(read_bytes(out / "animation.xml"), "Anims"), clips, build)
    _, anim = read_binary(raw, True, [], "anim")
    check_references(anim, build)
    return build, entries, raw, anim, sorted(warnings)
