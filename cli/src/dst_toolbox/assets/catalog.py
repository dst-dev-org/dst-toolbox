"""Read-only mod inventory. Keep only searchable summaries, never pixel buffers."""

from pathlib import Path
import os
import unicodedata

from ..errors import Problem, limit
from .atlas import xmlio
from .files import read_bytes
from .inspection import read_binary, read_zip
from .validation import validate

SUFFIXES = {".zip", ".xml", ".tex"}


def key(name):
    return unicodedata.normalize("NFC", name).casefold()


def junction(path):
    return getattr(path, "is_junction", lambda: False)()


def files(root):
    if root.is_symlink() or not root.is_dir() or junction(root):
        raise Problem("input_unavailable", "需要普通输入目录", status=2)
    paths = {}
    stack = [root]
    visited = 0
    while stack:
        directory = stack.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                visited += 1
                limit(visited, 50000, "directory_entries")
                if entry.name.startswith("."):
                    continue
                path = Path(entry.path)
                if entry.is_symlink() or junction(path):
                    raise Problem("unsafe_path", "扫描范围内不接受链接或联接点", status=2)
                name = path.relative_to(root).as_posix()
                if not name.isprintable():
                    raise Problem("unsafe_path", "路径含不可显示字符", status=2)
                if entry.is_dir(follow_symlinks=False):
                    limit(len(path.relative_to(root).parts), 64, "directory_depth")
                    stack.append(path)
                elif entry.is_file(follow_symlinks=False):
                    if key(name) in paths:
                        raise Problem("duplicate_path", "存在大小写或规范化重名文件", path=name)
                    paths[key(name)] = name
    return dict(sorted(paths.items()))


def summarize(path):
    if path.suffix.lower() == ".xml":
        data, warnings = xmlio.inspect(path)
        return {"kind": "atlas", "texture": data["texture"],
                "elements": [e["name"] for e in data["elements"]],
                "policy": data["detected_policy"]}, warnings
    warnings = []
    if path.suffix.lower() == ".tex":
        _, data = read_binary(read_bytes(path), False, warnings, "ktex")
        top = data.get("mips", [{}])[0]
        return {"kind": "texture", "width": top.get("width"), "height": top.get("height"),
                "format": data.get("format")}, warnings
    data = read_zip(read_bytes(path), False, warnings)
    if data["kind"] == "anim":
        warnings.append("external_build")
    elif data["kind"] in ("build", "combined"):
        validate(data, warnings)
    result = {"kind": data["kind"]}
    if "anim" in data:
        result["animations"] = [{k: v for k, v in action.items() if k != "frames"}
                                for action in data["anim"].get("animations", [])]
    if "build" in data:
        result["build"] = data["build"]["name"]
        result["symbols"] = [{k: s[k] for k in ("name", "id", "frame_count")}
                             for s in data["build"]["symbols"]]
    return result, warnings


def inventory(root, paths):
    items, issues = [], []
    size = records = 0
    for name in paths.values():
        path = root / name
        if path.suffix.lower() not in SUFFIXES:
            continue
        size += path.stat().st_size
        limit(size, 1024 ** 3, "catalog_bytes")
        limit(len(items) + len(issues) + 1, 10000, "catalog_entries")
        try:
            info, warnings = summarize(path)
        except Problem as error:
            if error.code in {"limit_exceeded", "missing_defusedxml"}:
                raise
            severity = "error" if error.status == 1 or error.code == "missing_texture" else "warning"
            issues.append({"path": name, "code": error.code, "severity": severity})
            continue
        records += sum(len(info.get(k, [])) for k in ("animations", "symbols", "elements"))
        limit(records, 100000, "catalog_records")
        items.append({"path": name, **info})
        for code in dict.fromkeys(warnings):
            issues.append({"path": name, "code": code,
                           "severity": "error" if code == "missing_texture" else "warning"})
    return items, issues


def searchable(item):
    yield item["path"]
    yield item.get("build", "")
    for track in item.get("animations", []):
        yield track["bank"] or str(track["bank_id"])
        yield track["name"]
    for symbol in item.get("symbols", []):
        yield symbol["name"] or str(symbol["id"])
    yield from item.get("elements", [])


def catalog(options):
    root = Path(options.file)
    if not 1 <= options.limit <= 500 or options.offset < 0:
        raise Problem("invalid_arguments", "limit 取 1–500，offset 不得为负", status=2)
    items, issues = inventory(root, files(root))
    query = key(options.query)
    matches = [item for item in items if (not options.kind or options.kind == item["kind"])
               and any(query in key(v) for v in searchable(item))]
    start = options.offset
    end = start + options.limit
    return {"kind": "catalog", "items": matches[start:end], "total": len(matches), "scanned": len(items),
            "next_offset": end if end < len(matches) else None,
            "issues": issues[:200], "issue_count": len(issues)}, ["catalog_issues"] if issues else []
