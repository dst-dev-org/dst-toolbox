"""Build composition by copying original texture pages and remapping vertex ranges."""

from pathlib import Path

from ...errors import Problem, limit
from .. import records
from ..files import flat_name, publish, read_bytes, staging
from ..inspection import read_zip
from ..validation import validate


def overrides(arguments):
    result = {}
    for value in arguments:
        target, _, rest = value.partition("=")
        filename, _, symbol = rest.rpartition(":")  # A Windows drive may contain a colon.
        if not target or not filename or not symbol or target in result:
            raise Problem("invalid_override", "须为 TARGET=ZIP:SYMBOL，目标不能重复", status=2)
        result[target] = Path(filename), symbol
    return result


def load(path, warnings):
    parts = {}
    data = read_zip(read_bytes(path), True, warnings, payloads=parts)
    if "build" not in data:
        raise Problem("missing_build", "需要含 Build 与纹理页的 ZIP", status=2)
    validate(data, warnings)
    build = data["build"]
    if parts.keys() - {"build.bin", "anim.bin", *build["pages"]}:
        raise Problem("unsupported_members", "源包有额外成员，无法保证保留", status=2)
    return build, parts


def by_name(build, name):
    matches = [s for s in build["symbols"] if s["name"] == name]
    if len(matches) != 1:
        raise Problem("unknown_symbol" if not matches else "ambiguous_symbol",
                      "无法按名称唯一确定 Symbol", status=2)
    return matches[0]


def selection(options, base, packages, mapping):
    original = packages[base][0]
    if options.operation == "split":
        for name in options.symbol:
            symbol = by_name(original, name)
            yield symbol, base, symbol
    elif options.operation == "merge":
        for path in (base, *map(Path, options.others)):
            for symbol in packages[path][0]["symbols"]:
                yield symbol, path, symbol
    else:
        for name in mapping:
            by_name(original, name)
        for symbol in original["symbols"]:
            if symbol["name"] in mapping:
                path, name = mapping[symbol["name"]]
                yield symbol, path, by_name(packages[path][0], name)
            else:
                yield symbol, base, symbol


def assemble(name, selected, packages):
    symbols, vertices, names = [], [], {}
    labels = set()
    parts, page_names = {}, {}
    for target, source, symbol in selected:
        key, label = target["id"], target["name"]
        if key in names or label in labels:
            raise Problem("duplicate_symbol", "Symbol ID 或名称冲突", symbol_id=key)
        names[key] = label
        if label is not None:
            labels.add(label)
        build, payloads = packages[source]
        frames = []
        for frame in symbol["frames"]:
            start, size = frame["vertex_start"], frame["vertex_count"]
            limit(len(vertices) + size, 100000, "detail_vertices")
            frames.append({**frame, "vertex_start": len(vertices)})
            for vertex in build["vertices"][start:start + size]:
                page = int(vertex[5])
                if (source, page) not in page_names:
                    index = len(page_names)
                    limit(index + 1, 16, "build_pages")
                    page_names[source, page] = index
                    parts[f"atlas-{index}.tex"] = payloads[build["pages"][page]]
                vertices.append([*vertex[:5], page_names[source, page]])
        symbols.append({"id": key, "frames": frames})
    if not parts:
        raise Problem("empty_build", "所选 Symbol 没有可用纹理页", status=2)
    doc = {"kind": "build", "version": 6, "name": name, "pages": list(parts),
           "symbols": symbols, "vertices": vertices,
           "names": [{"id": k, "name": v} for k, v in names.items() if v is not None]}
    parts["build.bin"] = records.encode(doc)
    return parts, len(symbols)


def run(options):
    target = Path(options.out)
    if target.suffix.lower() != ".zip":
        raise Problem("invalid_output", "输出须为 ZIP", status=2)
    if options.name is not None:
        flat_name(options.name)
    base = Path(options.file)
    extra = list(map(Path, getattr(options, "others", [])))
    mapping = overrides(getattr(options, "override", []))
    extra.extend(p for p, _ in mapping.values())
    paths = list(dict.fromkeys([base, *extra]))
    limit(len(paths), 8, "build_sources")
    warnings = []
    with staging(target) as stage:
        packages = {}
        total = 0
        for path in paths:
            build, parts = load(path, warnings)
            total += sum(map(len, parts.values()))
            limit(total, 128 * 1024 * 1024, "combined_bytes")
            packages[path] = build, parts
            if path != base and "anim.bin" in parts:
                warnings.append("source_anim_ignored")
        name = options.name or packages[base][0]["name"]
        chosen = selection(options, base, packages, mapping)
        output, count = assemble(name, chosen, packages)
        anim = packages[base][1].get("anim.bin")
        if anim is not None:
            if options.operation == "split":
                warnings.append("build_only")
            else:
                output["anim.bin"] = anim
                if options.operation == "replace":
                    warnings.append("bounds_not_recomputed")
        path = stage / "result.zip"
        records.checked_zip(path, output, warnings)
        report = {"kind": "build_edit", "name": name, "symbol_count": count,
                  "page_count": sum(n.endswith(".tex") for n in output),
                  "anim_preserved": "anim.bin" in output, "texture_reencoded": False}
        return report, publish(path, target), list(dict.fromkeys(warnings))
