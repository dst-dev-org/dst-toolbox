"""Resolve explicit Build inputs before checking a preview's Symbol references."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ...errors import Problem, limit
from ..files import read_bytes
from ..inspection import read_binary, read_zip
from ..symbols import project
from ..symbols.edit import overrides
from ..symbols.convert import decode_pages, page_info
from ..validation import FrameIndex, check_references, validate


@dataclass
class Scene:
    anim: dict
    index: FrameIndex
    pages: dict
    sources: list
    warnings: list
    members: dict
    work_pixels: int = 0


def read_source(path, warnings):
    raw = read_bytes(path)
    payloads = {}
    if raw.startswith(b"ANIM"):
        _, anim = read_binary(raw, True, warnings, "anim")
        data = {"kind": "anim", "anim": anim}
    else:
        data = read_zip(raw, True, warnings, payloads=payloads)
        if data["kind"] == "anim" and set(payloads) != {"anim.bin"}:
            raise Problem("unsupported_members", "分离的动画包只能有 anim.bin", status=2)
    # Validate binary layouts and texture headers now, references after mapping.
    validate({k: v for k, v in data.items() if k != "anim"}, warnings)
    return data, payloads


def load(filename, builds, replacements, stage, binary, timeout):
    explicit = overrides(replacements)
    base = Path(filename)
    defaults = [base, *map(Path, builds)]
    paths = list(dict.fromkeys([*defaults, *(p for p, _ in explicit.values())]))
    limit(len(paths), 8, "source_count")
    candidates = defaultdict(list)
    named = {}
    textures = {}
    warnings = []
    pixels = 0
    for i, path in enumerate(paths):
        data, payloads = read_source(path, warnings)
        if path == base:
            if "anim" not in data:
                raise Problem("missing_anim", "预览需要 ANIM", status=2)
            anim = data["anim"]
            members = {k: project.digest(v) for k, v in payloads.items()}
        if "build" not in data:
            if i:
                raise Problem("missing_build", "配套包缺少 Build", status=2, source=i)
            continue
        build = data["build"]
        pages = page_info(data, payloads)
        pixels += sum(p["width"] * p["height"] for p in pages)
        limit(pixels, 32 * 1024 * 1024, "page_pixels")
        symbols = project.preview_records(build, pages, warnings)
        for symbol in symbols:
            if symbol["name"] is not None and (path, symbol["name"]) in named:
                raise Problem("ambiguous_symbol", "同一 Build 中有同名 Symbol", status=2)
            entry = i, build["name"], symbol
            if path in defaults:
                candidates[symbol["id"]].append(entry)
            named[path, symbol["name"]] = entry
        folder = stage / f"source{i}"
        folder.mkdir()
        textures[i] = decode_pages(data, payloads, folder, binary, timeout)
    if not textures:
        raise Problem("missing_build", "缺少 Build，请提供完整动画 ZIP（render 另支持 --build）", status=2)

    used = {e["symbol_id"] for a in anim["animations"] for f in a["frames"] for e in f["elements"]}
    if explicit.keys() - {anim["names"].get(key) for key in used}:
        raise Problem("unknown_target", "替换目标未在动画中引用", status=2)
    selected, sources, pages_by_id = [], [], {}
    for key in sorted(used):
        name = anim["names"].get(key)
        if name in explicit:
            source = named.get(explicit[name])
            if source is None:
                raise Problem("unknown_source", "指定 Build 中没有该 Symbol", status=2, symbol_id=key)
        else:
            matches = candidates[key]
            if not matches:
                raise Problem("missing_symbol", "所给 Build 均缺少引用的 Symbol", symbol_id=key)
            if len(matches) > 1:
                raise Problem("ambiguous_symbol", "多个 Build 含同一 Symbol，请显式替换", status=2,
                              symbol_id=key, sources=[m[0] for m in matches])
            source = matches[0]
        i, build_name, symbol = source
        selected.append({**symbol, "id": key})
        pages_by_id[key] = textures[i]
        sources.append({"symbol_id": key, "target": name, "source": i, "build": build_name,
                        "symbol": symbol["name"], "override": name in explicit})
    limit(sum(len(s["frames"]) for s in selected), 8192, "resolved_frames")
    limit(sum(len(str(item)) for item in sources), 1024 * 1024, "source_report")
    resolved = {"symbols": selected}
    check_references(anim, resolved)
    return Scene(anim, FrameIndex(resolved), pages_by_id, sources, list(dict.fromkeys(warnings)), members)
