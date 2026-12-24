"""Read-only mod inventory. Keep only searchable summaries, never pixel buffers."""

from dataclasses import dataclass
from pathlib import Path
import os
import unicodedata

from ..errors import Problem, limit
from .atlas import xmlio
from .files import is_link, read_bytes
from .inspection import read_binary, read_zip
from .validation import validate

SUFFIXES = {".zip", ".xml", ".tex"}


def key(name):
    return unicodedata.normalize("NFC", name).casefold()


@dataclass
class Budget:
    """One aggregate limit across the target and all explicit reference mods."""
    visited: int = 0
    entries: int = 0
    bytes: int = 0
    records: int = 0

    def charge(self, path, maximum):
        size = path.stat().st_size
        # Skip a single oversized file before opening or charging it.
        limit(size, maximum, "input_bytes")
        self.bytes += size
        limit(self.bytes, 1024 ** 3, "catalog_bytes")


def files(root, budget=None):
    budget = budget or Budget()
    if is_link(root) or not root.is_dir():
        raise Problem("input_unavailable", "需要普通输入目录", status=2)
    paths = {}
    stack = [root]
    while stack:
        directory = stack.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                budget.visited += 1
                limit(budget.visited, 50000, "directory_entries")
                if entry.name.startswith("."):
                    continue
                path = Path(entry.path)
                if is_link(path):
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


def summarize(path, budget):
    if path.suffix.lower() == ".xml":
        # Preflight the page as well: many XML files can reuse the same large TEX.
        budget.charge(path, 1024 * 1024)
        raw = read_bytes(path, 1024 * 1024)
        try:
            texture, _ = xmlio.parse(raw)
        except Problem as error:
            if error.code == "invalid_atlas" and xmlio.xml_reader()(raw, forbid_dtd=True).tag != "Atlas":
                return None, ["non_atlas_xml"]
            raise
        page = path.with_name(texture)
        if not is_link(page) and page.is_file():
            budget.charge(page, 64 * 1024 * 1024)
        budget.charge(path, 1024 * 1024)
        data, warnings = xmlio.inspect(path)
        return {"kind": "atlas", "texture": data["texture"],
                "elements": [e["name"] for e in data["elements"]],
                "policy": data["detected_policy"]}, warnings
    budget.charge(path, 64 * 1024 * 1024)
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


def inventory(root, paths, budget=None):
    budget = budget or Budget()
    items, issues = [], []
    for name in paths.values():
        path = root / name
        if path.suffix.lower() not in SUFFIXES:
            continue
        budget.entries += 1
        limit(budget.entries, 10000, "catalog_entries")
        try:
            info, warnings = summarize(path, budget)
        except Problem as error:
            field = error.context.get("field")
            if error.code == "missing_defusedxml" or field == "catalog_bytes":
                raise
            severity = "error" if error.status == 1 or error.code == "missing_texture" else "warning"
            issue = {"path": name, "code": error.code, "severity": severity}
            if error.code == "limit_exceeded":
                issue["field"] = field
            issues.append(issue)
            continue
        if info is None:
            issues.append({"path": name, "code": warnings[0], "severity": "warning"})
            continue
        budget.records += sum(len(info.get(k, [])) for k in ("animations", "symbols", "elements"))
        limit(budget.records, 100000, "catalog_records")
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
