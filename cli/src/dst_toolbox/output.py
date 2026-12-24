"""Human summaries and a single bounded UTF-8 report per invocation."""

import json

from .errors import limit


def text_lines(report):
    data = report["data"]
    command = report["command"]
    if not report["passed"]:
        yield f"{report['code']}  {report['message']}"
        for key, value in data.items():
            yield value if key == "usage" else f"  {key} = {value}"
    elif "help" in data:
        yield data["help"].rstrip()
    elif command == "version":
        yield "dst-toolbox " + data["version"]
    elif command == "doctor":
        yield f"{data['action'] or 'dst-toolbox'} 可用  ·  Python {data['python']}  ·  {data['system']} {data['machine']}"
    elif command == "capabilities":
        yield "可用命令  " + ", ".join(data["actions"])
        yield "依赖  " + ", ".join(data["requires"])
        yield "只读格式  " + ", ".join(data["formats"])
        yield "转换依赖  Pillow, ktech  ·  XML 需要 defusedxml  ·  SCML 需要 klei-scml-stage，反编译另需 krane"
    elif command == "selftest":
        yield f"{data['platform']} {data['machine']}  ·  {len(data['checks'])} 项通过"
        for item in report["artifacts"]:
            yield "  " + item["path"]
        if report["warnings"]:
            yield "警告  " + ", ".join(report["warnings"])
    elif command in ("assets.catalog", "assets.audit", "wiki.read", "wiki.search", "source.query"):
        yield json.dumps(data, ensure_ascii=False, indent=2)
        if report["warnings"]:
            yield "警告  " + ", ".join(report["warnings"])
    elif report["artifacts"]:
        if data.get("kind") == "batch":
            yield f"{command}  ·  {data['count']} 个文件 → {data['to'].upper()}"
        elif data.get("kind") == "anim_edit":
            yield f"{command}  ·  重算 {data['bounds_updated']} 帧包围盒"
        elif data.get("kind") == "build_edit":
            yield f"{command}  ·  {data['name']}  ·  {data['symbol_count']} 个 Symbol，{data['page_count']} 页"
        elif data.get("kind") == "binary":
            yield f"{command}  ·  {data['format']} v{data['version']}  ·  {data['bytes']} B"
        elif data.get("kind") == "diff":
            verdict = "成员一致" if data["equal"] else "成员有变化"
            yield f"{verdict}  ·  比较 {data['compared_frames']} 帧，{data['changed_pixels']} 个像素变化"
        elif data.get("kind") == "scml":
            yield f"{command}  ·  {data['project']}  ·  {data['status']}"
        elif data.get("kind") in ("build", "combined"):
            yield f"{command}  ·  {data['symbol_count']} 个 Symbol，{data['frame_count']} 帧，{len(data['pages'])} 页"
            for action in data.get("animations", []):
                yield f"  {action['name']}  ·  方向 {action['facing']}  ·  {action['frame_count']} 帧 / {action['fps']} fps"
        else:
            yield f"{command}  ·  {data['width']} × {data['height']}  ·  {data['format']}"
        if report["warnings"]:
            yield "警告  " + ", ".join(report["warnings"])
        for item in report["artifacts"]:
            yield f"  {item['path']}  {item['bytes']} B"
    else:
        yield f"{command}  ·  {data['container']} / {data['kind']}"
        if data["checks"]:
            yield "已校验  " + ", ".join(data["checks"])
        else:
            yield "已读取，未执行引用校验"
        if data["not_checked"]:
            yield "未检查  " + ", ".join(data["not_checked"])
        if report["warnings"]:
            yield "警告  " + ", ".join(report["warnings"])
        yield json.dumps(
            {k: v for k, v in data.items() if k not in ("container", "kind", "checks", "not_checked")},
            ensure_ascii=False,
            indent=2,
        )


def render(report, as_json):
    if as_json:
        output = json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # Also stay on one line for consumers using str.splitlines().
        for character in ("\u0085", "\u2028", "\u2029"):
            output = output.replace(character, f"\\u{ord(character):04x}")
    else:
        output = "\n".join(text_lines(report))
    encoded = (output + "\n").encode("utf-8")
    limit(len(encoded), 8 * 1024 * 1024, "output_bytes")
    return encoded
