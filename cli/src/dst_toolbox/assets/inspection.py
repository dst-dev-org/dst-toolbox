"""Read-only asset entry point."""

from pathlib import Path

from ..errors import Problem, limit
from . import anim, archive, build, ktex
from .reader import Reader
from .validation import validate

MAGIC = {b"ANIM": "anim", b"BILD": "build", b"KTEX": "ktex"}


def read_binary(raw, details, warnings, expected=None):
    if len(raw) < 4:
        raise Problem("truncated", "文件头不足四字节")
    kind = MAGIC.get(raw[:4])
    if expected and kind != expected:
        raise Problem("wrong_magic", "ZIP 成员与所需格式不符", expected=expected)
    if not kind:
        raise Problem("unsupported_format", "无法识别文件头", status=2)
    reader = Reader(raw)
    try:
        if kind == "ktex":
            result = ktex.parse(reader)
        elif kind == "anim":
            result = anim.parse(reader, details)
        else:
            result = build.parse(reader, details)
    except Problem as exc:
        exc.context["format"] = kind
        raise
    warnings.extend(reader.warnings)
    return kind, result


def read_zip(raw, details, warnings, *, payloads=None):
    data = {"container": "zip", "members": [], "textures": {}}
    for name, content in archive.members(raw):
        if payloads is not None:
            payloads[name] = content
        data["members"].append(name)
        expected = {"anim.bin": "anim", "build.bin": "build"}.get(name)
        if name.lower().endswith(".tex"):
            expected = "ktex"
        if expected:
            try:
                _, parsed = read_binary(content, details, warnings, expected)
            except Problem as exc:
                exc.context["member_index"] = len(data["members"]) - 1
                raise
            if expected == "ktex":
                data["textures"][name] = parsed
            else:
                data[expected] = parsed

    if "build" in data:
        data["kind"] = "combined" if "anim" in data else "build"
        pages = data["build"].get("pages", [])
        missing = [i for i, name in enumerate(pages) if name not in data["textures"]]
        if missing:
            warnings.append("missing_texture")
            data["missing_pages"] = missing
    elif "anim" in data:
        data["kind"] = "anim"
    elif {"build.xml", "animation.xml"}.intersection(data["members"]):
        data["kind"] = "legacy_xml"
        warnings.append("legacy_xml")
    else:
        data["kind"] = "zip"
        warnings.append("unrecognized_package")
    return data


def read_file(filename, details, warnings):
    path = Path(filename)
    if not path.is_file():
        raise Problem("input_unavailable", "输入不是可读的普通文件", status=2)
    with path.open("rb") as stream:
        raw = stream.read(archive.MAX_INPUT + 1)
    limit(len(raw), archive.MAX_INPUT, "input_bytes")
    if raw[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return read_zip(raw, details, warnings)
    kind, result = read_binary(raw, details, warnings)
    if kind == "build" and result.get("pages"):
        warnings.append("external_textures_unchecked")
    return {"kind": kind, "container": "binary", kind: result}


def examine(filename, *, build_file=None, details=False, validating=False):
    warnings = []
    data = read_file(filename, details, warnings)
    if build_file is not None:
        if data["kind"] != "anim":
            raise Problem("unexpected_build", "--build 仅适用于纯动画输入", status=2)
        try:
            other = read_file(build_file, details, warnings)
        except Problem as exc:
            exc.context["input"] = "build"
            raise
        if "build" not in other:
            raise Problem("expected_build", "配套输入中未找到 BILD", status=2)
        data["build_container"] = other["container"]
        for key in ("build", "textures", "missing_pages"):
            if key in other:
                data[key] = other[key]
    if data["kind"] == "anim" and "build" not in data:
        warnings.append("missing_build")
    if validating:
        validate(data, warnings)
    else:
        data["checks"] = []
    unchecked = []
    if "anim" in data:
        unchecked.append("dynamic_overrides")
        if not validating:
            unchecked.append("symbol_frames")
    if "build" in data and "texture_pages" not in data["checks"]:
        unchecked.append("texture_pages")
    if "ktex" in data or data.get("textures"):
        unchecked.append("pixels")
    data["not_checked"] = unchecked
    if not details:
        for action in data.get("anim", {}).get("animations", []):
            del action["frames"]
        for symbol in data.get("build", {}).get("symbols", []):
            del symbol["frames"]
    return data, list(dict.fromkeys(warnings))
