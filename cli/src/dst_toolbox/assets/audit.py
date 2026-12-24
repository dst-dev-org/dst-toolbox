"""Cross-check explicit resource references. Lua is parsed by Full Moon, never executed."""

from bisect import bisect_left
from collections import defaultdict
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..errors import Problem, limit
from . import backend
from .catalog import Budget, files, inventory, key
from .files import read_bytes
from .paths import member_key
from .reader import strhash
from .references import Source, bank_name, extra_sources

# Deliberately exclude concatenations, escaped strings and computed names.
LITERAL = re.compile(r"""'([^'\\]*)'|"([^"\\]*)"|\[\[([^\]]*)\]\]""")
LOCAL = re.compile(rb"local\b")
PATH_WRAPPER = re.compile(r"((?:(?:GLOBAL|_G|env)\.)?resolvefilepath)\s*\((.*)\)", re.S)
SET_BANK = {"SetBank", "SetBankAndPlayAnimation"}
SET_BUILD = {"SetBuild", "AddOverrideBuild"}
METHODS = SET_BANK | SET_BUILD | {"PlayAnimation", "PushAnimation", "OverrideSymbol"}


def literal(expression):
    match = LITERAL.fullmatch(expression.strip())
    if match:
        return next(group for group in match.groups() if group is not None)
    return None


def parse_lua(binary, source, work):
    path = work / "input.lua"
    path.write_bytes(source)
    output = work / "facts.json"
    with output.open("wb") as stream:
        status = backend.invoke(binary, work, ["audit", "input.lua", "input.lua"], 20, stdout=stream)
    try:
        doc = json.loads(read_bytes(output, 32 * 1024 * 1024))
        if status not in (0, 1) or doc["coverage"]["status"] not in ("complete", "partial", "failed"):
            raise ValueError
        anchors = {a["id"]: a for a in doc["anchors"]}
        calls = lua_references(source, doc["records"], anchors)
        diagnostics = []
        for item in doc["coverage"].get("diagnostics", []):
            if item.get("severity") != "info":
                anchor = anchors.get(item.get("anchor_id"))
                diagnostics.append({"code": item["code"], "line": anchor["start"]["line"] if anchor else None})
                if len(diagnostics) == 20:
                    break
        return doc["coverage"]["status"], calls, diagnostics
    except (ValueError, TypeError, KeyError, RecursionError):
        raise Problem("parser_failed", "Full Moon 未返回有效解析结果", status=2) from None


def lua_references(source, records, anchors):
    # A local wrapper only shadows its actual call sites, even in the same function.
    shadowed = sorted(anchors[r["anchor_id"]]["start"]["byte"] for r in records
                      if r["kind"] == "call" and r["data"]["callee"].endswith("resolvefilepath")
                      and r["data"]["resolution"]["state"] != "unresolved")
    calls = []
    for record in records:
        if record["kind"] not in ("call", "assignment"):
            continue
        anchor = anchors[record["anchor_id"]]
        start = anchor["start"]["byte"]
        if (record["kind"] == "assignment" and record["data"]["target"] in ("icon", "icon_atlas")
                and LOCAL.match(source, start)):
            continue
        index = bisect_left(shadowed, start)
        record["shadowed"] = index < len(shadowed) and shadowed[index] < anchor["end"]["byte"]
        calls.append((anchor["start"]["line"], record))
    return calls


def path_literal(expression, record):
    match = PATH_WRAPPER.fullmatch(expression.strip())
    if match and not record["shadowed"]:
        expression = match[2]
    return literal(expression)


class References:
    def __init__(self, paths, items, issues, extra, strict):
        self.local = Source("local", paths, items)
        self.sources = [self.local, *extra]
        self.strict = strict
        self.issues = issues
        self.non_atlas = {i["path"] for i in issues
                          if i["source"] == "local" and i["code"] == "non_atlas_xml"}
        self.used = set()
        self.calls = 0
        for item in items:
            if "elements" in item:
                page = Path(item["path"]).with_name(item["texture"]).as_posix()
                actual = paths.get(key(page))
                if actual:
                    self.used.add(actual)
                    if actual != page:
                        self.issue(item["path"], "case_mismatch", error=True, target=page, actual=actual)
        for name, packages in self.local.builds.items():
            if len(packages) > 1:
                self.issue(packages[0]["path"], "duplicate_build", target=name, count=len(packages))

    def issue(self, path, code, *, error=False, source="local", **info):
        limit(len(self.issues) + 1, 30000, "audit_issues")
        self.issues.append({"code": code, "severity": "error" if error else "warning",
                            "path": path, "source": source, **info})

    def unknown(self, where, code, target, **info):
        self.issue(**where, code=code if self.strict else "external_or_unknown",
                   error=self.strict, target=target, **info)

    def declared(self, name, where, *, atlas=False, element=None, location=None):
        try:
            normalized = member_key(name)
        except Problem:
            self.issue(**where, code="unsafe_reference", error=True)
            return
        for source in self.sources:
            actual = source.paths.get(normalized)
            if actual:
                break
        else:
            self.unknown(where, "missing_asset", name)
            return
        source.hits += 1
        if source is self.local:
            self.used.add(actual)
        if actual != name:
            self.issue(**where, code="case_mismatch", target=name, actual=actual,
                       error=True, source=source.origin)
        if atlas:
            entries = source.atlases.get(actual)
            if entries is None:
                # A path alone (e.g. in a manifest) cannot establish its contents.
                wrong_format = actual in self.non_atlas or not normalized.endswith(".xml")
                self.issue(**where, code="unverified_atlas", target=name, source=source.origin,
                           error=source is self.local and wrong_format)
            elif element and element not in entries:
                self.issue(**(location or where), code="missing_element", target=element,
                           error=True, source=source.origin)

    def build(self, name, where, symbol=None):
        matches = [source for source in self.sources if name in source.builds]
        if not matches:
            self.unknown(where, "missing_build", name)
            return
        source = matches[0]
        packages = source.builds[name]
        source.hits += 1
        if source is self.local:
            self.used.update(p["path"] for p in packages)
        if len(packages) > 1 or (source is not self.local and len(matches) > 1):
            self.issue(**where, code="ambiguous_reference", target=name, source=source.origin)
        elif symbol:
            hashed = strhash(symbol) if symbol.isascii() else None
            if not any(s["name"] == symbol or (hashed is not None and s["id"] == hashed)
                       for s in packages[0]["symbols"]):
                self.issue(**where, code="missing_symbol", target=symbol, error=True, source=source.origin)

    def bank(self, name, where):
        # A mod can add actions to an existing bank without redefining it.
        keys = (bank_name(name), strhash(name)) if name.isascii() else (name,)
        matches = []
        for source in self.sources:
            found = [bank for bank in keys if bank in source.banks]
            if found:
                source.hits += 1
                for bank in found:
                    matches.append(source.banks[bank])
                    if source is self.local:
                        self.used.update(source.bank_paths[bank])
        if not matches:
            self.unknown(where, "missing_bank", name)
        return matches

    def inventory_items(self, filename, calls):
        # Pair only unambiguous assignments on the same component in the same function.
        groups = defaultdict(lambda: defaultdict(list))
        for line, record in calls:
            if record["kind"] != "assignment":
                continue
            data = record["data"]
            owner, _, field = data["target"].rpartition(".")
            if (filename == "modinfo.lua" and not owner and field in {"icon_atlas", "icon"}
                    and record["subject_symbol_id"].endswith(":<chunk>")):
                field = "atlasname" if field == "icon_atlas" else "imagename"
            elif not owner.endswith(".components.inventoryitem") or field not in {"atlasname", "imagename"}:
                continue
            expression = data["expression"]
            value = path_literal(expression, record) if field == "atlasname" else literal(expression)
            groups[record["subject_symbol_id"], owner][field].append((line, None if record["guards"] else value))
        for fields in groups.values():
            images = fields.get("imagename", [])
            for line, name in fields.get("atlasname", []):
                if not name:
                    self.issue(filename, "dynamic_reference", line=line)
                    continue
                element = location = None
                if images:
                    if len(images) != 1 or len(fields["atlasname"]) != 1 or not images[0][1]:
                        self.issue(filename, "dynamic_reference", line=line)
                    else:
                        image_line, image = images[0]
                        element = image if image.endswith(".tex") else image + ".tex"
                        location = {"path": filename, "line": image_line}
                self.declared(name, {"path": filename, "line": line}, atlas=True,
                              element=element, location=location)

    def scan(self, filename, calls):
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
                elif owner not in {"GLOBAL", "_G", "env"}:
                    continue
            if receiver and name not in METHODS:
                continue
            if name not in METHODS | {"Asset", "RegisterInventoryItemAtlas", "AddMinimapAtlas"}:
                continue
            self.calls += 1
            where = {"path": filename, "line": line, "call": name}
            scope = record["subject_symbol_id"], receiver
            if name in SET_BANK:
                banks.pop(scope, None)
            if call["resolution"]["state"] == "ambiguous":
                self.issue(**where, code="dynamic_reference")
                continue
            values = [literal(v) for v in args[:3]] + [None] * 3
            first, second, third = values[:3]
            if name == "Asset" and len(args) > 1:
                second = path_literal(args[1], record)
            elif name in {"RegisterInventoryItemAtlas", "AddMinimapAtlas"} and args:
                first = path_literal(args[0], record)
            if name == "Asset" and first and first not in {"ANIM", "ATLAS", "IMAGE", "ATLAS_BUILD"}:
                continue
            if not first or (name == "Asset" and not second):
                self.issue(**where, code="dynamic_reference")
            elif name == "Asset":
                self.declared(second, where, atlas=first in {"ATLAS", "ATLAS_BUILD"})
            elif name in {"RegisterInventoryItemAtlas", "AddMinimapAtlas"}:
                register = name == "RegisterInventoryItemAtlas"
                self.declared(first, where, atlas=True, element=second if register else None)
                if register and not second:
                    self.issue(**where, code="dynamic_reference")
            elif not receiver:
                self.issue(**where, code="unknown_receiver")
            elif name in SET_BUILD:
                self.build(first, where)
            elif name == "OverrideSymbol":
                if second:
                    self.build(second, where, third)
                if not second or not third:
                    self.issue(**where, code="dynamic_reference")
            else:
                if name in SET_BANK:
                    bank, matches = first, self.bank(first, where)
                    if not record["guards"]:
                        banks[scope] = bank, matches
                    if name == "SetBank":
                        continue
                    action = second
                elif scope in banks:
                    bank, matches = banks[scope]
                    action = first
                else:
                    self.issue(**where, code="unknown_bank", target=first)
                    continue
                if not action:
                    self.issue(**where, code="dynamic_reference")
                elif matches and not any(action in actions for actions in matches):
                    self.unknown(where, "missing_animation", action, bank=bank)


def audit(options, binary):
    root = Path(options.file)
    budget = Budget()
    paths = files(root, budget)
    items, issues = inventory(root, paths, budget)
    for issue in issues:
        issue["source"] = "local"
    extra = extra_sources(options, budget, issues)
    refs = References(paths, items, issues, extra, options.strict_local)
    lua = [p for k, p in paths.items() if k.endswith(".lua")]
    limit(len(lua), 2000, "lua_files")
    total = 0
    with TemporaryDirectory() as work:
        for name in lua:
            path = root / name
            if path.stat().st_size > 2 * 1024 * 1024:
                refs.issue(name, "limit_exceeded", field="lua_bytes")
                continue
            source = read_bytes(path, 2 * 1024 * 1024)
            total += len(source)
            limit(total, 64 * 1024 * 1024, "lua_bytes")
            try:
                state, calls, diagnostics = parse_lua(binary, source, Path(work))
            except Problem as error:
                if error.code != "limit_exceeded":
                    raise
                refs.issue(name, "limit_exceeded", field="lua_facts_bytes")
                continue
            if state != "complete":
                refs.issue(name, "lua_" + state, diagnostics=diagnostics)
            if state != "failed":
                refs.scan(name, calls)
    unused = [item["path"] for item in items if item["path"] not in refs.used]
    errors = sum(i["severity"] == "error" for i in issues)
    issues.sort(key=lambda i: i["severity"] != "error")
    data = {"kind": "audit", "lua_files": len(lua), "assets": len(items), "calls": refs.calls,
            "issues": issues[:500], "issue_count": len(issues), "errors": errors,
            "strict_local": refs.strict, "sources": [s.summary() for s in refs.sources],
            "unused_candidates": unused[:200], "unused_count": len(unused),
            "not_checked": ["runtime", "unspecified_external_assets", "dynamic_values"]}
    if errors:
        raise Problem("asset_issues", "发现资源或引用错误", **data)
    warnings = list(dict.fromkeys(i["code"] for i in issues))
    if not lua:
        warnings.append("no_lua_files")
    return data, warnings
