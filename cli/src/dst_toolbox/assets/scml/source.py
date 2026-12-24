"""Validate a bounded Spriter sprite/bone project before passing a private snapshot to C++."""

import math
import re
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from ...errors import Problem, limit
from .. import texture
from ..atlas.xmlio import xml_reader
from ..files import flat_name, is_link, read_bytes
from ..symbols.project import MAX_PIXELS

MAX_SCML = 1024 * 1024


def require(ok, code="invalid_scml", **context):
    if not ok:
        raise Problem(code, "SCML 结构、字段或引用不符合要求", **context)


def parse(raw, tag):
    try:
        root = xml_reader()(raw, forbid_dtd=True)
    except (ET.ParseError, ValueError, LookupError, UnicodeError):
        raise Problem("invalid_xml", "XML 无效或包含 DTD、实体声明") from None
    require(root.tag == tag)
    return root


def name(value):
    require(value and re.fullmatch(r"[A-Za-z0-9_. -]{1,128}", value), "unsupported_name")
    flat_name(value)
    return value


def number(node, key, default=None):
    text = node.get(key, default)
    require(text is not None and re.fullmatch(r"[0-9]{1,8}", text), field=key)
    return int(text)


def indexed(nodes):
    result = {}
    for node in nodes:
        key = number(node, "id")
        require(key not in result, "duplicate_id", id=key)
        result[key] = node
    return result


def check_tree(root):
    pending = [(root, 0)]
    while pending:
        node, depth = pending.pop()
        limit(depth, 14, "xml_depth")
        for key, text in node.attrib.items():
            if key in (
                "x",
                "y",
                "pivot_x",
                "pivot_y",
                "angle",
                "scale_x",
                "scale_y",
                "a",
                "offset_x",
                "offset_y",
            ):
                try:
                    value = float(text)
                except ValueError:
                    raise Problem("invalid_number", "坐标需要有效数字", field=key) from None
                require(
                    math.isfinite(value) and abs(value) <= 1e6 and "_" not in text,
                    "invalid_number",
                    field=key,
                )
            if key == "spin":
                require(text in ("-1", "0", "1"), field=key)
        pending.extend((child, depth + 1) for child in node)


def resize_canvas(node, old, new):
    """Keep pixel anchors measured from the upper left. Spriter measures Y from below."""
    for attr, before, after in zip(("pivot_x", "pivot_y"), old, new):
        if node.tag != "file" and attr not in node.attrib:
            continue
        value = float(node.get(attr, "0"))
        ratio = before / after
        updated = value * ratio if attr == "pivot_x" else 1 - (1 - value) * ratio
        require(abs(updated) <= 1e6, "invalid_number", field=attr)
        node.set(attr, str(updated))
    if node.tag == "file":
        node.set("width", str(new[0]))
        node.set("height", str(new[1]))


def resize_objects(root, resized):
    """Convert explicit object pivots only. Absent overrides inherit the resized file."""
    for obj in root.findall("entity/animation/timeline/key/object"):
        identity = number(obj, "folder"), number(obj, "file")
        if identity in resized:
            resize_canvas(obj, *resized[identity])


def check_image_paths(symbols):
    names, paths, parents = set(), set(), set()
    for symbol in symbols:
        label = name(symbol.get("name")).casefold()
        require(label not in names, "duplicate_symbol")
        names.add(label)
        for img in symbol.findall("file"):
            rel = img.get("name", "")
            require(0 < len(rel) < 256 and rel.endswith(".png"), "invalid_image_path")
            parts = tuple(flat_name(part) for part in rel.split("/"))
            paths.add(parts)
            parents.update(parts[:i] for i in range(1, len(parts)))
    require(paths.isdisjoint(parents), "image_path_conflict")


def snapshot_images(root, base, folder, allow_resize):
    paths, images, resized = {}, {}, {}
    total = 0
    symbols = indexed(root.findall("folder")).values()
    limit(sum(len(s.findall("file")) for s in symbols), 256, "scml_images")
    check_image_paths(symbols)
    for symbol in symbols:
        files = indexed(symbol.findall("file"))
        require(files and sorted(files) == list(range(len(files))), "unsupported_file_index")
        for img in files.values():
            rel = img.get("name")
            target = base
            for part in rel.split("/"):
                target /= part
                require(not is_link(target), "unsafe_path")
            stem = Path(rel).stem
            require(stem.lower() not in paths, "duplicate_image_key")
            raw = read_bytes(target)
            image = texture.png_image(raw)
            declared = number(img, "width"), number(img, "height")
            if image.size != declared:
                require(
                    allow_resize and min(declared) > 0,
                    "size_mismatch",
                    image=len(paths),
                    declared=declared,
                    actual=image.size,
                )
                resize_canvas(img, declared, image.size)
                resized[number(symbol, "id"), number(img, "id")] = declared, image.size
            limit(max(image.size), 2048, "symbol_side")
            total += image.width * image.height
            limit(total, MAX_PIXELS, "symbol_pixels")
            # Re-encode validated pixels so ancillary chunks and external paths never reach the sampler.
            copy = folder / rel
            copy.parent.mkdir(parents=True, exist_ok=True)
            image.save(copy, format="PNG")
            paths[stem.lower()] = rel
            images[stem] = image
    require(images, "missing_images")
    return images, set(paths.values()), resized


def ordered_keys(node, length):
    keys = indexed(node.findall("key"))
    require(keys, "empty_timeline")
    times = [number(keys[i], "time", "0") for i in sorted(keys)]
    require(times == sorted(set(times)) and max(times) <= length, "invalid_key_time")
    return keys


@dataclass
class Sprite:
    layer: str
    z: int
    symbol: str
    frame: int
    may_hide: bool


def key_spans(keys, length):
    """C++ interpolates in key ID order. Reject a mainline reference to a different time."""
    ordered = sorted(keys.items())
    spans = {}
    for i, (kid, key) in enumerate(ordered):
        following = ordered[(i + 1) % len(ordered)][1]
        end = number(following, "time", "0") if i + 1 < len(ordered) else length + 1
        spans[kid] = (number(key, "time", "0"), end, key[0], following[0])
    return spans


def active_key(ref, tracks, time):
    tid, kid = number(ref, "timeline"), number(ref, "key")
    require(tid in tracks and kid in tracks[tid], "bad_mainline_ref")
    start, end, obj, following = tracks[tid][kid]
    require(start <= time < end, "stale_mainline_ref", timeline=tid, key=kid, time=time)
    return tid, kid, obj, following


def parents_of(key, bones):
    refs = indexed(key.findall("bone_ref"))
    parents = {}
    for ident, ref in refs.items():
        tid, _, _, _ = active_key(ref, bones, number(key, "time", "0"))
        parents[ident] = (tid, number(ref, "parent") if "parent" in ref.attrib else None)
    require({x[0] for x in parents.values()} == bones.keys() and len(refs) == len(bones), "missing_bone")
    for ident in parents:
        seen = set()
        while ident is not None:
            require(ident in parents and ident not in seen, "invalid_bone_parent")
            seen.add(ident)
            ident = parents[ident][1]
    return parents


def prepare_clip(clip, warnings, folders):
    length = number(clip, "length")
    require(length >= 25, "short_animation", length_ms=length)
    limit(length, 60000, "length_ms")
    if length % 25:
        warnings.add("partial_tick")
    if clip.get("name", "").startswith("BUILD"):
        warnings.add("build_duration_rule")
    for meta in clip.findall("meta"):
        if not (meta.attrib or len(meta) or (meta.text or "").strip()):
            clip.remove(meta)
    if any(child.tag not in ("mainline", "timeline") for child in clip):
        raise Problem("unsupported_track", "暂不支持事件、声音或元数据轨道", status=2)
    require(len(clip.findall("mainline")) == 1)
    tracks = indexed(clip.findall("timeline"))
    limit(len(tracks), 256, "timelines")
    sprites, bones, layers = {}, {}, {}
    for tid, track in tracks.items():
        kind = track.get("object_type", "sprite")
        require(kind in ("sprite", "bone"), "unsupported_timeline")
        bone = kind == "bone"
        keys = ordered_keys(track, length)
        for k in keys.values():
            if k.get("spin", "1") != "1":
                warnings.add("shortest_arc")
            require(len(k) == 1 and k[0].tag == ("bone" if bone else "object"), "unsupported_timeline")
            if k.get("curve_type", "linear") != "linear":
                warnings.add("curve_approximated")
            if not bone:
                number(k[0], "folder")
                number(k[0], "file")
                if float(k[0].get("a", "1")) != 1:
                    warnings.add("alpha_threshold")
            elif float(k[0].get("scale_x", "1")) != float(k[0].get("scale_y", "1")):
                warnings.add("nonuniform_bone_scale")
        if bone:
            require(number(keys[min(keys)], "time", "0") == 0, "missing_bone_first_key")
            bones[tid] = key_spans(keys, length)
        else:
            sprites[tid] = key_spans(keys, length)
            layers[f"t{tid}"] = name(track.get("name", "").split("/")[-1])
        # Stable aliases let two timelines have the same layer name.
        track.set("name", f"t{tid}")
    require(sprites, "empty_timeline")
    layout = []
    hierarchy = None
    bound = {}
    for _, key in sorted(ordered_keys(clip.find("mainline"), length).items()):
        require(all(c.tag in ("object_ref", "bone_ref") for c in key), "unsupported_mainline")
        parents = parents_of(key, bones)
        if hierarchy is None:
            hierarchy = parents
        require(parents == hierarchy, "changing_bone_hierarchy")
        live = {}
        for ref in indexed(key.findall("object_ref")).values():
            tid, kid, obj, following = active_key(ref, sprites, number(key, "time", "0"))
            parent = number(ref, "parent") if "parent" in ref.attrib else None
            require(parent is None or parent in parents, "bad_bone_ref")
            require(bound.setdefault((tid, kid), parent) == parent, "changing_parent")
            alias = f"t{tid}"
            require(alias not in live, "duplicate_timeline_ref")
            live[alias] = Sprite(
                layers[alias],
                number(ref, "z_index", "0"),
                folders[number(obj, "folder")],
                number(obj, "file"),
                min(float(o.get("a", "1")) for o in (obj, following)) < 0.5,
            )
        require(live, "empty_mainline")
        layout.append((number(key, "time", "0"), live))
    require(layout[0][0] == 0, "missing_first_key")
    require(len(bound) == sum(map(len, sprites.values())), "unreferenced_key")
    return length, layout, set(layers)


def snapshot(path, folder, stem, allow_resize=False):
    require(not is_link(path.parent), "unsafe_path")
    root = parse(read_bytes(path, MAX_SCML), "spriter_data")
    check_tree(root)
    images, paths, resized = snapshot_images(root, path.parent, folder, allow_resize)
    files = {
        (number(f, "id"), number(img, "id")) for f in root.findall("folder") for img in f.findall("file")
    }
    for obj in root.findall("entity/animation/timeline/key/object"):
        identity = number(obj, "folder"), number(obj, "file")
        require(identity in files, "bad_image_ref")
    resize_objects(root, resized)
    folders = {number(f, "id"): f.get("name") for f in root.findall("folder")}
    clips = {}
    seen = set()
    warnings = {"canvas_resized"} if resized else set()
    total = 0
    for entity in indexed(root.findall("entity")).values():
        bank = name(entity.get("name"))
        for clip in indexed(entity.findall("animation")).values():
            key = bank, name(clip.get("name"))
            folded = bank.lower(), key[1].lower()
            require(folded not in seen, "duplicate_animation", bank=bank, animation=key[1])
            seen.add(folded)
            limit(len(clips) + 1, 64, "animations")
            length, layout, aliases = prepare_clip(clip, warnings, folders)
            total += ((length + 24) // 25) * (len(clip.findall("timeline")) + 1)
            limit(total, 50000, "sample_records")
            clips[key] = (length, layout, aliases)
    require(clips, "missing_animation")
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    limit(len(xml), MAX_SCML, "scml_bytes")
    (folder / (stem + ".scml")).write_bytes(xml)
    return clips, images, paths, warnings
