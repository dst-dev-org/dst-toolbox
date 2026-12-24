"""Data-only audit sources. Never discover adjacent mods or evaluate their Lua."""

from collections import defaultdict
import json
from pathlib import Path

from ..errors import Problem, limit
from .catalog import files, inventory, key
from .files import is_link, read_bytes
from .json_fields import unique_fields
from .paths import member_key


def bank_name(name):
    # Keep named banks separate even when two distinct names hash to the same ID.
    return name.lower() if name.isascii() else name


class Source:
    """One namespace. Banks may be extended across packages and sources."""

    def __init__(self, origin, paths, items=()):
        self.origin = origin
        self.paths = paths
        self.builds = defaultdict(list)
        self.banks = defaultdict(set)
        self.bank_paths = defaultdict(set)
        self.atlases = {}
        self.hits = 0
        for item in items:
            if "build" in item:
                self.builds[item["build"]].append(item)
            for track in item.get("animations", ()):
                bank = bank_name(track["bank"]) if track["bank"] else track["bank_id"]
                self.banks[bank].add(track["name"])
                self.bank_paths[bank].add(item["path"])
            if "elements" in item:
                self.atlases[item["path"]] = set(item["elements"])

    def summary(self):
        return {"source": self.origin, "paths": len(self.paths), "builds": len(self.builds),
                "banks": len(self.banks), "atlases": len(self.atlases), "hits": self.hits}


def valid_name(name):
    return isinstance(name, str) and 0 < len(name) <= 1024 and name.isprintable() and bool(name.strip())


def names(values):
    if not isinstance(values, list) or not all(valid_name(value) for value in values):
        raise ValueError
    result = set(values)
    if len(result) != len(values):
        raise ValueError
    return result


def manifest(path):
    """v1 uses paths[] and banks/builds/atlases maps of names to string arrays."""
    raw = read_bytes(Path(path), 4 * 1024 * 1024)
    source = Source("vanilla", {})
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
        if (not isinstance(doc, dict) or set(doc) - {"version", "paths", "banks", "builds", "atlases"}
                or type(doc.get("version")) is not int or doc["version"] != 1):
            raise ValueError
        paths = names(doc.get("paths", []))
        for field in ("banks", "builds", "atlases"):
            mapping = doc.get(field, {})
            if not isinstance(mapping, dict):
                raise ValueError
            for name, entries in mapping.items():
                if not valid_name(name):
                    raise ValueError
                values = names(entries)
                if field == "banks":
                    source.banks[bank_name(name)].update(values)
                elif field == "builds":
                    source.builds[name].append({"symbols": [{"name": v, "id": None} for v in values]})
                else:
                    if not name.casefold().endswith(".xml"):
                        raise ValueError
                    paths.add(name)
                    source.atlases[name] = values
        for path in paths:
            if member_key(path) in source.paths:
                raise ValueError
            source.paths[key(path)] = path
    except (ValueError, RecursionError, Problem):
        raise Problem("invalid_manifest", "需要有效的 UTF-8 原版资源清单 JSON v1", status=2) from None
    return source


def extra_sources(options, budget, issues):
    limit(len(options.extra_mod), 8, "extra_mods")
    sources = []
    if any(not folder.strip() for folder in options.extra_mod):
        raise Problem("invalid_arguments", "--extra-mod 需要明确的目录", status=2)
    seen = [Path(options.file)]
    for number, folder in enumerate(options.extra_mod, 1):
        root = Path(folder)
        if not is_link(root) and root.is_dir() and any(root.samefile(other) for other in seen):
            continue
        paths = files(root, budget)
        seen.append(root)
        items, skipped = inventory(root, paths, budget)
        source = Source(f"extra-mod:{number}", paths, items)
        sources.append(source)
        # Findings in a dependency do not prove defects in the audited mod.
        for issue in skipped:
            issues.append({**issue, "severity": "warning", "source": source.origin})
    if options.vanilla_manifest is not None:
        sources.append(manifest(options.vanilla_manifest))
    return sources
