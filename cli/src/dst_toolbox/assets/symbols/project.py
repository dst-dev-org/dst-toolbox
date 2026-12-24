"""Editable workspace backed by the original BILD and an optional verbatim ANIM."""

import hashlib
import json
import math
from copy import deepcopy
from dataclasses import dataclass

from PIL import Image

from ...errors import Problem, limit
from .. import texture
from ..atlas.manifest import unique_fields
from ..files import is_link, read_bytes
from ..inspection import read_binary
from ..validation import check_references
from .mesh import rectangles, unsupported
from .writer import MAX_PAGES

MAX_PIXELS = 16 * 1024 * 1024
MAX_FRAMES = 2048
MAX_JSON = 16 * 1024 * 1024


@dataclass
class Project:
    original: dict
    rebuilt: dict
    entries: dict
    anim: dict | None
    anim_raw: bytes | None
    edits: list
    warnings: list


def digest(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def source_fingerprint(manifest):
    """Catch accidental changes to the evidence that cannot be derived from build.bin."""
    keys = ("source_sha256", "build_sha256", "anim_sha256", "pages")
    if not all(k in manifest for k in keys):
        mismatch("source")
    evidence = [manifest[k] for k in keys]
    evidence.append([f["sha256"] for _, f in frames(manifest["symbols"])])
    return digest(json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode("ascii"))


def describe(build, pages):
    """Only validated pixel coordinates and generated identifiers can select source regions."""
    limit(len(pages), MAX_PAGES, "build_pages")
    limit(build["frame_count"], MAX_FRAMES, "build_frames")
    if not build["frame_count"]:
        unsupported("empty_build")
    sizes = [(p["width"], p["height"]) for p in pages]
    pixels = quads = 0
    symbols = []
    for symbol in build["symbols"]:
        key = symbol["id"]
        frames = []
        for frame in symbol["frames"]:
            n = frame["framenum"]
            w, h = frame["w"], frame["h"]
            if not w.is_integer() or not h.is_integer() or min(w, h) <= 0:
                unsupported("invalid_canvas")
            limit(max(w, h), 2048, "symbol_side")
            pixels += int(w * h)
            quads += frame["vertex_count"] // 6
            limit(pixels, MAX_PIXELS, "symbol_pixels")
            limit(quads, 16666, "total_quads")
            try:
                parts = rectangles(frame, build["vertices"], sizes)
            except Problem as exc:
                exc.context.update(symbol_id=key, frame=n)
                raise
            frames.append(
                {
                    **frame,
                    "file": f"s{key:08x}_f{n}.png",
                    "pivot_px": [w / 2 - frame["x"], h / 2 - frame["y"]],
                    "rectangles": parts,
                }
            )
        symbols.append({"id": key, "name": symbol["name"], "frames": frames})
    return symbols


def expanded_records(build, pages):
    """Legacy exporters could record SCML dimensions but write larger PNG rectangles."""
    working = dict(build, symbols=deepcopy(build["symbols"]))
    for _, frame in frames(working["symbols"]):
        start = frame["vertex_start"]
        vertices = build["vertices"][start : start + frame["vertex_count"]]
        if not vertices:
            continue
        for axis, (center, size) in enumerate((("x", "w"), ("y", "h"))):
            origin = frame[center] - frame[size] / 2
            edge = max(v[axis] for v in vertices) - origin
            # Keep the original top-left and only extend the far edge. describe() rechecks
            # the integer grid, UV translation, page bounds, overlaps and pixel budgets.
            extra = max(0, round(edge) - frame[size])
            frame[center] += extra / 2
            frame[size] += extra
    return describe(working, pages)


def preview_records(build, pages, warnings):
    try:
        return describe(build, pages)
    except Problem as exc:
        if (
            warnings is None
            or exc.code != "unsupported_mesh"
            or exc.context.get("reason") != "out_of_bounds"
        ):
            raise
        records = expanded_records(build, pages)
        warnings.append("canvas_expanded")
        return records


def frames(symbols):
    for symbol in symbols:
        for frame in symbol["frames"]:
            yield symbol["id"], frame


def restore(frame, images):
    image = Image.new("RGBA", (int(frame["w"]), int(frame["h"])))
    for part in frame["rectangles"]:
        image.paste(images[part["page"]].crop(part["source"]), part["box"])
    return image


def save(folder, source, payloads, build, pages, symbols, images):
    for _, frame in frames(symbols):
        path = folder / frame["file"]
        texture.save_verified(restore(frame, images), path)
        frame["sha256"] = digest(read_bytes(path))
    for name in ("build.bin", "anim.bin"):
        if name in payloads:
            (folder / name).write_bytes(payloads[name])
    manifest = {
        "version": 1,
        "source_sha256": digest(source),
        "build_sha256": digest(payloads["build.bin"]),
        "anim_sha256": digest(payloads.get("anim.bin")),
        "name": build["name"],
        "pages": pages,
        "symbols": symbols,
    }
    manifest["source_fingerprint"] = source_fingerprint(manifest)
    raw = (json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    limit(len(raw), MAX_JSON, "manifest_bytes")
    (folder / "build.json").write_bytes(raw)


def mismatch(field):
    raise Problem("manifest_mismatch", "清单与原始 Build 工程不一致", field=field)


def read_snapshot(folder, manifest):
    raw = read_bytes(folder / "build.bin")
    if digest(raw) != manifest.get("build_sha256"):
        mismatch("build_sha256")
    warnings = []
    _, build = read_binary(raw, True, warnings, "build")
    anim_raw = anim = None
    path = folder / "anim.bin"
    if manifest.get("anim_sha256") is not None or path.exists() or is_link(path):
        anim_raw = read_bytes(path)
        if digest(anim_raw) != manifest.get("anim_sha256"):
            mismatch("anim_sha256")
        _, anim = read_binary(anim_raw, True, warnings, "anim")
    for warning in warnings:
        if warning.startswith("unsupported_"):
            raise Problem(warning, "不支持该二进制版本", status=2)
    if anim is not None:
        check_references(anim, build)
    return build, anim, anim_raw, warnings


def same_field(expected, value):
    """Preserve integer identities in JSON. Only geometry may use either number type."""
    if isinstance(expected, float):
        return type(value) in (int, float) and value == expected
    if type(value) is not type(expected):
        return False
    if isinstance(expected, dict):
        return expected.keys() == value.keys() and all(
            same_field(v, value[k]) for k, v in expected.items()
        )
    if isinstance(expected, list):
        return len(expected) == len(value) and all(same_field(a, b) for a, b in zip(expected, value))
    return value == expected


def valid_pivot(pivot):
    return (
        isinstance(pivot, list)
        and len(pivot) == 2
        and all(type(v) in (int, float) and -1e6 <= v <= 1e6 and math.isfinite(v) for v in pivot)
    )


def check_manifest(manifest, build):
    pages = manifest.get("pages")
    if (
        not isinstance(pages, list)
        or len(pages) != len(build["pages"])
        or manifest.get("name") != build["name"]
    ):
        mismatch("pages_or_name")
    for name, page in zip(build["pages"], pages):
        if (
            not isinstance(page, dict)
            or page.get("name") != name
            or not all(type(page.get(k)) is int and 0 < page[k] <= 8192 for k in ("width", "height"))
        ):
            mismatch("page")
    expected = describe(build, pages)
    given = manifest.get("symbols")
    if not isinstance(given, list) or len(given) != len(expected):
        mismatch("symbols")
    for old, symbol in zip(expected, given):
        if (
            not isinstance(symbol, dict)
            or symbol.get("name") != old["name"]
            or not same_field(old["id"], symbol.get("id"))
            or not isinstance(symbol.get("frames"), list)
            or len(symbol["frames"]) != len(old["frames"])
        ):
            mismatch("symbol")
        for base, frame in zip(old["frames"], symbol["frames"]):
            if not isinstance(frame, dict):
                mismatch("frame")
            for k, v in base.items():
                if k != "pivot_px" and not same_field(v, frame.get(k)):
                    mismatch(k)
            if not valid_pivot(frame.get("pivot_px")):
                mismatch("pivot_px")
            if not isinstance(frame.get("sha256"), str) or len(frame["sha256"]) != 64:
                mismatch("sha256")
    if manifest.get("source_fingerprint") != source_fingerprint(manifest):
        mismatch("source_fingerprint")
    return given


def load(path, allow_resize):
    try:
        manifest = json.loads(
            read_bytes(path, MAX_JSON).decode("utf-8"), object_pairs_hook=unique_fields
        )
    except (ValueError, RecursionError):
        raise Problem("invalid_manifest", "需要 UTF-8 build.json") from None
    if not isinstance(manifest, dict) or not same_field(1, manifest.get("version")):
        raise Problem("unsupported_manifest", "需要版本 1 的 Build 清单", status=2)
    folder = path.parent
    if is_link(folder):
        raise Problem("unsafe_path", "工程目录不能是链接")
    original, anim, anim_raw, warnings = read_snapshot(folder, manifest)
    symbols = check_manifest(manifest, original)
    registered = {f["file"] for _, f in frames(symbols)}
    for child in folder.iterdir():
        if child.suffix.lower() == ".png" and child.name not in registered:
            raise Problem("unregistered_png", "发现未登记的 PNG")
    rebuilt = {**original, "symbols": deepcopy(original["symbols"])}
    entries = {}
    edits = []
    pixels = 0
    for (key, frame), (_, item) in zip(frames(rebuilt["symbols"]), frames(symbols), strict=True):
        n = frame["framenum"]
        raw = read_bytes(folder / item["file"])
        image = texture.png_image(raw)
        w, h = image.size
        limit(max(w, h), 2048, "symbol_side")
        pixels += w * h
        limit(pixels, MAX_PIXELS, "symbol_pixels")
        resized = (w, h) != (frame["w"], frame["h"])
        if resized and not allow_resize:
            raise Problem("size_mismatch", "尺寸变化需显式使用 --allow-resize", symbol_id=key, frame=n)
        px, py = item["pivot_px"]
        pivot_changed = [px, py] != [frame["w"] / 2 - frame["x"], frame["h"] / 2 - frame["y"]]
        changed = digest(raw) != item["sha256"]
        if resized or changed or pivot_changed:
            edits.append(
                {
                    "symbol_id": key,
                    "frame": n,
                    "image_changed": changed,
                    "resized": resized,
                    "pivot_changed": pivot_changed,
                    "old_size": [frame["w"], frame["h"]],
                    "new_size": [w, h],
                    "old_pivot_px": [frame["w"] / 2 - frame["x"], frame["h"] / 2 - frame["y"]],
                    "new_pivot_px": [px, py],
                }
            )
        if resized or pivot_changed:
            frame.update(w=w, h=h, x=w / 2 - px, y=h / 2 - py)
        entries[key, n] = {"name": item["file"], "image": image}
    return Project(original, rebuilt, entries, anim, anim_raw, edits, warnings)
