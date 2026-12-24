"""Cross-check explicit local references. Lua is parsed by Full Moon, never executed."""

from collections import defaultdict
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..errors import Problem, limit
from .catalog import files, inventory, key
from .files import read_bytes
from .paths import member_key
from .reader import strhash

# Deliberately exclude concatenations, escaped strings, wrappers and computed names.
LITERAL = re.compile(r"""'([^'\\]*)'|"([^"\\]*)"|\[\[([^\]]*)\]\]""")
METHODS = {"SetBank", "SetBuild", "PlayAnimation", "PushAnimation", "OverrideSymbol"}


def literal(expression):
    match = LITERAL.fullmatch(expression.strip())
    if match:
        return next(group for group in match.groups() if group is not None)
    return None


def parse_lua(binary, source, work):
    path = work / "input.lua"
    path.write_bytes(source)
    output = work / "facts.json"
    try:
        with output.open("wb") as stream:
            result = subprocess.run([binary, "audit", "input.lua", path], cwd=work,
                                    stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.DEVNULL,
                                    timeout=20)
    except subprocess.TimeoutExpired:
        raise Problem("backend_timeout", "Lua 解析超时", status=2) from None
    try:
        doc = json.loads(read_bytes(output, 32 * 1024 * 1024))
        if result.returncode not in (0, 1) or doc["coverage"]["status"] not in ("complete", "partial", "failed"):
            raise ValueError
        lines = {anchor["id"]: anchor["start"]["line"] for anchor in doc["anchors"]}
        calls = [(lines[r["anchor_id"]], r) for r in doc["records"] if r["kind"] in ("call", "assignment")]
        return doc["coverage"]["status"], calls
    except (ValueError, TypeError, KeyError, RecursionError):
        raise Problem("parser_failed", "Full Moon 未返回有效解析结果", status=2) from None


class References:
    def __init__(self, paths, items, issues):
        self.paths = paths
        self.issues = issues
        self.used = set()
        self.calls = 0
        self.builds = defaultdict(list)
        self.banks = defaultdict(list)
        self.atlases = {}
        for item in items:
            if "build" in item:
                self.builds[item["build"]].append(item)
            if "animations" in item:
                for bank in {a["bank"] for a in item["animations"] if a["bank"]}:
                    self.banks[bank].append(item)
            if "elements" in item:
                self.atlases[item["path"]] = item
                page = Path(item["path"]).with_name(item["texture"]).as_posix()
                self.used.add(page)
                if key(page) in paths and paths[key(page)] != page:
                    self.issue(item["path"], "case_mismatch", error=True, target=page)
        for name, packages in self.builds.items():
            if len(packages) > 1:
                self.issue(packages[0]["path"], "duplicate_build", target=name, count=len(packages))

    def issue(self, path, code, *, error=False, **info):
        limit(len(self.issues) + 1, 30000, "audit_issues")
        self.issues.append({"code": code, "severity": "error" if error else "warning", "path": path, **info})

    def declared(self, name, where, *, external=False):
        try:
            member_key(name)
        except Problem:
            self.issue(**where, code="unsafe_reference", error=True)
            return None
        actual = self.paths.get(key(name))
        if not actual and external:
            self.issue(**where, code="external_or_unknown", target=name)
        elif not actual:
            self.issue(**where, code="missing_asset", target=name, error=True)
        elif actual != name:
            self.issue(**where, code="case_mismatch", target=name, actual=actual, error=True)
        if actual:
            self.used.add(actual)
        return actual

    def resolve(self, mapping, name, where):
        packages = mapping.get(name, [])
        if not packages:
            self.issue(**where, code="external_or_unknown", target=name)
        elif len(packages) > 1:
            self.issue(**where, code="ambiguous_reference", target=name)
        self.used.update(p["path"] for p in packages)
        return packages[0] if len(packages) == 1 else None

    def inventory_items(self, filename, calls):
        # Pair only unambiguous assignments on the same component in the same function.
        groups = defaultdict(lambda: defaultdict(list))
        for line, record in calls:
            if record["kind"] != "assignment":
                continue
            data = record["data"]
            owner, _, field = data["target"].rpartition(".")
            if not owner.endswith(".components.inventoryitem") or field not in {"atlasname", "imagename"}:
                continue
            value = literal(data["expression"]) if not record["guards"] else None
            groups[record["subject_symbol_id"], owner][field].append((line, value))
        for fields in groups.values():
            if "atlasname" not in fields:
                continue
            images = fields.get("imagename", [])
            for line, name in fields["atlasname"]:
                if not name:
                    self.issue(filename, "dynamic_reference", line=line)
                    continue
                atlas = self.atlases.get(self.declared(name, {"path": filename, "line": line}, external=True))
                if not atlas or not images:
                    continue
                if len(images) != 1 or len(fields["atlasname"]) != 1 or not images[0][1]:
                    self.issue(filename, "dynamic_reference", line=line)
                    continue
                location, image = images[0]
                element = image if image.endswith(".tex") else image + ".tex"
                if element not in atlas["elements"]:
                    self.issue(filename, "missing_element", line=location, target=element, error=True)

    def scan(self, filename, calls, partial=False):
        if not partial:
            self.inventory_items(filename, calls)
        banks = {}
        for line, record in calls:
            if record["kind"] != "call":
                continue
            call = record["data"]
            name = call["callee"]
            receiver = call["receiver"]
            args = call["arguments"]
            if call["resolution"]["state"] == "resolved":
                continue
            if not receiver and "." in name:
                owner, _, name = name.rpartition(".")
                if name in METHODS and args and args[0] == owner:
                    receiver, args = owner, args[1:]
                elif owner != "GLOBAL":
                    continue
            if receiver and name not in METHODS:
                continue
            if partial and name != "Asset":
                continue
            if name not in METHODS | {"Asset", "RegisterInventoryItemAtlas", "AddMinimapAtlas"}:
                continue
            self.calls += 1
            where = {"path": filename, "line": line, "call": name}
            values = [literal(v) for v in args[:3]] + [None] * 3
            first, second, third = values[:3]
            scope = record["subject_symbol_id"], receiver
            if name == "SetBank":
                banks.pop(scope, None)
            if name == "Asset" and first and first not in {"ANIM", "ATLAS", "IMAGE", "ATLAS_BUILD"}:
                continue
            if not first or (name in {"Asset", "RegisterInventoryItemAtlas"} and not second):
                self.issue(**where, code="dynamic_reference")
            elif name == "Asset":
                self.declared(second, where)
            elif name in {"RegisterInventoryItemAtlas", "AddMinimapAtlas"}:
                atlas = self.atlases.get(self.declared(first, where, external=name == "RegisterInventoryItemAtlas"))
                if atlas and second and name == "RegisterInventoryItemAtlas" and second not in atlas["elements"]:
                    self.issue(**where, code="missing_element", target=second, error=True)
            elif not receiver:
                self.issue(**where, code="unknown_receiver")
            elif name == "SetBank":
                package = self.resolve(self.banks, first, where)
                if package and not record["guards"]:
                    banks[scope] = first, package
            elif name == "SetBuild":
                self.resolve(self.builds, first, where)
            elif name == "OverrideSymbol":
                if not second or not third:
                    self.issue(**where, code="dynamic_reference")
                    continue
                package = self.resolve(self.builds, second, where)
                if package and not any(s["name"] == third or (third.isascii() and s["id"] == strhash(third))
                                       for s in package["symbols"]):
                    self.issue(**where, code="missing_symbol", target=third, error=True)
            elif scope not in banks:
                self.issue(**where, code="unknown_bank", target=first)
            else:
                bank, package = banks[scope]
                if not any(a["bank"] == bank and a["name"] == first for a in package["animations"]):
                    self.issue(**where, code="missing_animation", target=first, bank=bank, error=True)


def audit(options, binary):
    root = Path(options.file)
    paths = files(root)
    items, issues = inventory(root, paths)
    refs = References(paths, items, issues)
    lua = [p for k, p in paths.items() if k.endswith(".lua")]
    limit(len(lua), 2000, "lua_files")
    total = 0
    with TemporaryDirectory() as work:
        for name in lua:
            source = read_bytes(root / name, 2 * 1024 * 1024)
            total += len(source)
            limit(total, 64 * 1024 * 1024, "lua_bytes")
            state, calls = parse_lua(binary, source, Path(work))
            if state != "complete":
                refs.issue(name, "lua_" + state)
            if state != "failed":
                refs.scan(name, calls, partial=state == "partial")
    unused = [item["path"] for item in items if item["path"] not in refs.used]
    errors = sum(i["severity"] == "error" for i in issues)
    issues.sort(key=lambda i: i["severity"] != "error")
    data = {"kind": "audit", "lua_files": len(lua), "assets": len(items), "calls": refs.calls,
            "issues": issues[:500], "issue_count": len(issues), "errors": errors,
            "unused_candidates": unused[:200], "unused_count": len(unused),
            "not_checked": ["runtime", "external_assets", "dynamic_values"]}
    if errors:
        raise Problem("asset_issues", "发现本地资源或引用错误", **data)
    warnings = list(dict.fromkeys(i["code"] for i in issues))
    if not lua:
        warnings.append("no_lua_files")
    return data, warnings
