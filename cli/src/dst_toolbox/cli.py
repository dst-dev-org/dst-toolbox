"""Command routing and the versioned report boundary."""

import argparse
import platform
import sys

from . import __version__, assets, queries, workflows
from .assets import backend
from .assets.anim import DIRECTIONS
from .assets.atlas import xmlio
from .errors import Problem
from .output import render

CONVERSIONS = (
    "assets.batch",
    "assets.atlas.preview",
    "assets.tex.pack",
    "assets.tex.unpack",
    "assets.atlas.pack",
    "assets.atlas.unpack",
    "assets.build.pack",
    "assets.build.unpack",
    "assets.anim.pack",
    "assets.anim.unpack",
    "assets.anim.render",
    "assets.anim.diff",
)
ACTIONS = (
    "wiki.read", "wiki.search", "source.query",
    "capabilities",
    "doctor",
    "selftest",
    "assets.catalog", "assets.audit", "assets.image", "assets.anim.edit",
    "assets.build.merge",
    "assets.build.split",
    "assets.build.replace",
    "assets.binary.export",
    "assets.binary.import",
    "assets.inspect",
    "assets.validate",
    "assets.atlas.inspect",
    *CONVERSIONS,
)
MIN_PYTHON = (3, 11)


class HelpRequested(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        if sys.version_info >= (3, 14):
            kwargs["color"] = False
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        # Include only registered option names, never echo user-supplied values.
        details = {}
        if message.startswith("argument "):
            flag = message[9:].partition(":")[0]
            if flag in self._option_string_actions:
                details["option"] = flag
        elif "required:" in message:
            missing = message.partition("required:")[2].strip().split(", ")
            known = set(self._option_string_actions)
            known.update(a.metavar or a.dest for a in self._actions if not a.option_strings)
            details["required"] = [flag for flag in missing if flag in known]
        raise Problem(
            "invalid_arguments",
            "参数不符合用法，请查看 --help",
            status=2,
            usage=self.format_usage().strip(), **details,
        )

    def print_help(self, file=None):
        raise HelpRequested(self.format_help())


def backend_option(command):
    command.add_argument(
        "--backend-root", metavar="ABS", default=argparse.SUPPRESS, help="原生后端所在的绝对目录"
    )


def conversion_options(command, operation):
    command.add_argument("file", metavar="INPUT")
    command.add_argument("--out", required=True, help="新输出路径，拒绝覆盖")
    backend_option(command)
    command.add_argument("--timeout", type=int, default=60, help="后端时限，单位秒")
    if operation == "pack":
        command.add_argument("--compression", choices=("dxt5", "rgba"), default="dxt5")
        command.add_argument("--no-mipmaps", action="store_true", help="仅写入原始层")


def parser():
    root = Parser(prog="dst-toolbox", description="DST Toolbox · 美术资源、知识和源码查询")
    root.add_argument("--json", action="store_true", help="放在首位，输出一行 UTF-8 JSON")
    root.add_argument("--version", action="store_true", help="显示 CLI 版本")
    backend_option(root)
    commands = root.add_subparsers(dest="command")
    commands.add_parser("capabilities", help="列出已实现的动作")
    doctor = commands.add_parser("doctor", help="检查 Python 环境或指定动作")
    backend_option(doctor)
    doctor.add_argument(
        "--input-format", choices=("json", "scml"), help="指定 assets.anim.pack 输入类型"
    )
    doctor.add_argument("--for", dest="action", metavar="ACTION", help="例如 assets.validate")
    probe = commands.add_parser("selftest", help="运行自制样例或比对另一主机的自检目录")
    backend_option(probe)
    probe.add_argument("--out", metavar="DIR")
    probe.add_argument("--compare", metavar="DIR")
    queries.register(commands)
    group = commands.add_parser("assets", help="读取、校验或转换资源")
    sub = group.add_subparsers(dest="area", required=True)
    backend_option(workflows.scan_commands(sub))
    workflows.image_command(sub)
    for name, help_text in [("inspect", "读取结构和摘要"), ("validate", "检查结构和引用")]:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("file", metavar="FILE", help="ZIP、ANIM、BILD 或 KTEX 文件")
        cmd.add_argument("--build", metavar="FILE", help="为纯 ANIM 指定 BILD 或 Build ZIP")
        if name == "inspect":
            cmd.add_argument("--details", action="store_true", help="包括时间线、名称表和顶点")
    records = sub.add_parser("binary", help="ANIM 或 BILD 完整数据与 JSON 互转")
    ops = records.add_subparsers(dest="operation", required=True)
    for op in ("export", "import"):
        record = ops.add_parser(op)
        record.add_argument("file")
        record.add_argument("--out", required=True)
        if op == "export":
            record.add_argument("--kind", choices=("anim", "build"), help="从 ZIP 选择成员")
        else:
            record.add_argument("--base", metavar="ZIP", help="仅替换指定 ZIP 的对应成员")
    tex = sub.add_parser("tex", help="转换单张 PNG 和 KTEX")
    operations = tex.add_subparsers(dest="operation", required=True)
    for op in ("pack", "unpack"):
        conversion_options(operations.add_parser(op), op)
    batch = sub.add_parser("batch", help="平铺目录批量转换 PNG 或 TEX")
    conversion_options(batch, "batch")
    batch.add_argument("--to", required=True, choices=("png", "tex"))
    batch.add_argument("--compression", choices=("dxt5", "rgba"))
    batch.add_argument("--no-mipmaps", action="store_true")
    atlas = sub.add_parser("atlas", help="检查、拆分或创建单页图集")
    operations = atlas.add_subparsers(dest="operation", required=True)
    operations.add_parser("inspect").add_argument("file", metavar="XML")
    page = operations.add_parser("preview", help="TEX 和 UV 候选框预览")
    conversion_options(page, "preview")
    page.add_argument("--uv-policy", choices=("auto", *xmlio.OFFSETS), default="auto")
    for op in ("pack", "unpack"):
        cmd = operations.add_parser(op)
        conversion_options(cmd, op)
        cmd.add_argument("--uv-policy", choices=("auto", *xmlio.OFFSETS), default="auto")
        if op == "pack":
            cmd.add_argument("--isolate-mips", action="store_true", help="按 8 像素对齐，隔离第一层 mip 的 DXT 色块")
            cmd.add_argument("--name", required=True, help="不含扩展名的图集名")
    build = sub.add_parser("build", help="拆出 Symbol 帧或重建 Build，保留原动作")
    ops = build.add_subparsers(dest="operation", required=True)
    conversion_options(ops.add_parser("unpack", help="ZIP → 可编辑工程"), "unpack")
    pack = ops.add_parser("pack", help="build.json → 新 ZIP")
    conversion_options(pack, "pack")
    pack.add_argument("--strict", action="store_true", help="包围盒风险时停止")
    pack.add_argument("--allow-resize", action="store_true", help="允许 PNG 尺寸变化，保留像素枢轴")
    for op in ("merge", "split", "replace"):
        edit = ops.add_parser(op)
        edit.add_argument("file", metavar="BASE")
        edit.add_argument("--out", required=True)
        edit.add_argument("--name", required=op == "merge", help="输出 Build 名")
        if op == "merge":
            edit.add_argument("others", nargs="+", metavar="ZIP")
        elif op == "split":
            edit.add_argument("--symbol", required=True, action="append", help="选取 Symbol，可重复")
        else:
            edit.add_argument("--override", required=True, action="append", metavar="TARGET=ZIP:SYMBOL")
    anim = sub.add_parser("anim", help="动画编译、反编译、预览与对比")
    ops = anim.add_subparsers(dest="operation", required=True)
    workflows.edit_command(ops)
    pack = ops.add_parser("pack", help="JSON 或 SCML → 新 ZIP")
    conversion_options(pack, "pack")
    pack.add_argument("--build-name", help="指定 SCML 编译后的 ASCII Build 名，默认取文件名")
    pack.add_argument("--allow-resize", action="store_true", help="SCML 使用 PNG 实际尺寸，保留像素枢轴")
    unpack = ops.add_parser("unpack", help="ZIP → SCML、PNG 和转换报告")
    conversion_options(unpack, "unpack")
    unpack.add_argument("--build", metavar="FILE", help="纯 ANIM 的配套 Build ZIP")
    unpack.add_argument("--strict", action="store_true", help="仅发布重采样核验等价的工程")
    preview = ops.add_parser("render", help="渲染单帧、PNG 序列、GIF 或缩略图")
    conversion_options(preview, "render")
    preview.add_argument("--bank", help="ANIM 中的 Bank 名")
    preview.add_argument("--animation", help="动作名，不含方向后缀")
    preview.add_argument("--facing", choices=DIRECTIONS)
    mode = preview.add_mutually_exclusive_group()
    mode.add_argument("--frame", type=int, help="从 0 开始，省略时输出完整动作")
    mode.add_argument("--sheet", action="store_true", help="动作帧缩略图，省略选择条件时概览所有动作")
    preview.add_argument("--build", action="append", default=[], metavar="ZIP", help="追加 Build，可重复")
    preview.add_argument("--override", action="append", default=[], metavar="TARGET=ZIP:SYMBOL")
    preview.add_argument("--show-bounds", action="store_true", help="显示原始与重算包围盒")
    preview.add_argument("--show-pivots", action="store_true", help="标记各图层枢轴")
    preview.add_argument("--show-layers", action="store_true", help="标记图层和遮挡顺序")
    diff = ops.add_parser("diff", help="比较两个自含动画 ZIP，输出报告和像素差异图")
    conversion_options(diff, "diff")
    diff.add_argument("other", metavar="AFTER")
    return root


def requirements(action, root):
    if action == "selftest":
        requirements("assets.audit", root)
        return requirements("assets.anim.unpack", root)
    if action in ("wiki.read", "wiki.search", "source.query"):
        queries.modules(action.startswith("wiki."))
        return None
    if action and action.startswith("assets.atlas."):
        xmlio.xml_reader()
    if action in ("assets.audit", "assets.catalog"):
        xmlio.xml_reader()
        return backend.resolve(root, "fullmoon-dst") if action == "assets.audit" else None
    if action not in CONVERSIONS and action != "assets.image":
        return None
    binary = None if action == "assets.image" else backend.resolve(root)
    if action == "assets.anim.unpack":
        xmlio.xml_reader()
        backend.resolve(root, "krane")
        backend.resolve(root, "klei-scml-stage")
    try:
        from PIL import Image  # noqa: F401 - verify the native extension can load
    except ImportError:
        raise Problem("missing_pillow", "转换需要 Pillow", status=2, available=False) from None
    return binary


def execute(args, report):
    root = getattr(args, "backend_root", None)
    if args.version:
        if args.command:
            raise Problem("invalid_arguments", "--version 需单独使用", status=2)
        return {"version": __version__}, []
    if not args.command:
        raise Problem("invalid_arguments", "请选择命令，使用 --help 查看用法", status=2)
    if args.command == "capabilities":
        deps = {name: ["Pillow", "ktech"] if name in CONVERSIONS else []
                for name in ACTIONS if name.startswith("assets.")}
        deps.update({"wiki.read": ["PyYAML"], "wiki.search": ["PyYAML"], "source.query": []})
        deps["assets.audit"] = ["defusedxml", "fullmoon-dst"]
        deps["assets.catalog"] = ["defusedxml"]
        deps["assets.image"] = ["Pillow"]
        deps["assets.anim.unpack"].extend(["defusedxml", "klei-scml-stage", "krane"])
        deps["selftest"] = deps["assets.anim.unpack"] + ["fullmoon-dst"]
        for action, packages in deps.items():
            if action.startswith("assets.atlas."):
                packages.append("defusedxml")
        return {
            "actions": ACTIONS,
            "requires": ["Python >= 3.11"],
            "external_tools": ["ktech", "klei-scml-stage", "krane", "fullmoon-dst"],
            "scml_pack": ["Pillow", "ktech", "defusedxml", "klei-scml-stage"],
            "dependencies": deps,
            "xml_inspect": ["defusedxml"],
            "formats": ["ZIP", "SCML", "ANIM v4", "BILD v6", "KTEX 2D DXT5/RGBA", "KTEX 2D DXT1/DXT3 (read only)",
                        "PNG", "GIF", "Atlas XML", "JSON"],
        }, []
    if sys.version_info < MIN_PYTHON:
        raise Problem("unsupported_python", "请使用 Python 3.11 或更新版本", status=2, available=False)
    if args.command == "doctor":
        if args.action is not None and args.action not in ACTIONS:
            raise Problem("unsupported_action", "当前版本没有该动作", status=2, available=False)
        if args.input_format and args.action != "assets.anim.pack":
            raise Problem("invalid_arguments", "--input-format 只适用于 assets.anim.pack", status=2)
        requirements(args.action, root)
        if args.input_format == "scml":
            xmlio.xml_reader()
            backend.resolve(root, "klei-scml-stage")
        return {
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
            "action": args.action,
            "available": True,
        }, []
    if args.command == "selftest":
        requirements("selftest", root)
        from . import selftest

        commands = parser()

        def run_example(values):
            options = commands.parse_args(["assets", *map(str, values)])
            options.backend_root = root
            return execute(options, {"command": command_id(["assets", *values])})

        data, report["artifacts"], warnings = selftest.run(args, run_example)
        return data, warnings
    if args.command in ("wiki", "source"):
        return queries.run(args)
    if args.area in ("audit", "catalog") and not args.file:
        raise Problem("invalid_arguments", "请指定扫描目录", status=2)
    if args.area == "audit":
        from .assets.audit import audit

        return audit(args, requirements(report["command"], root))
    if args.area == "catalog":
        from .assets.catalog import catalog

        requirements(report["command"], root)
        return catalog(args)
    if args.area == "image":
        requirements(report["command"], root)
        from .assets import pictures

        data, report["artifacts"], warnings = pictures.render(args)
        return data, warnings
    if args.area == "anim" and args.operation == "edit":
        from .assets.animation import edit

        data, report["artifacts"], warnings = edit.run(args)
        return data, warnings
    if args.area == "build" and args.operation in ("merge", "split", "replace"):
        from .assets.symbols import edit

        data, report["artifacts"], warnings = edit.run(args)
        return data, warnings
    if args.area == "binary":
        from .assets import records

        data, report["artifacts"], warnings = records.convert(args)
        return data, warnings
    if args.area == "inspect" and args.file.lower().endswith(".xml"):
        if args.build:
            raise Problem("unexpected_build", "XML 图集不接受 --build", status=2)
        return xmlio.inspect(args.file)
    if args.area == "atlas" and args.operation == "inspect":
        return xmlio.inspect(args.file)
    if args.area in ("tex", "atlas", "build", "anim", "batch"):
        if not 1 <= args.timeout <= 600:
            raise Problem("invalid_arguments", "后端时限应为 1 至 600 秒", status=2)
        binary = requirements(report["command"], root)
        if args.area == "batch":
            from .assets import batch

            data, report["artifacts"], warnings = batch.run(args, binary)
            return data, warnings
        if args.operation == "preview":
            from .assets.atlas import preview

            data, report["artifacts"], warnings = preview.run(args, binary)
            return data, warnings
        if args.area == "tex":
            from .assets.texture import convert

            data, report["artifacts"] = convert(args, binary)
            return data, []
        if args.operation == "diff":
            from .assets.animation import diff

            data, report["artifacts"], warnings = diff.run(args, binary)
            return data, warnings
        if args.operation == "render":
            from .assets.animation.render import render_animation

            data, report["artifacts"], warnings = render_animation(args, binary)
            return data, warnings
        if args.area == "atlas":
            from .assets.atlas import convert as converter
        elif args.area == "anim":
            if args.operation == "unpack" or args.file.lower().endswith(".scml"):
                from .assets.scml import convert as converter
            else:
                if args.allow_resize or args.build_name is not None:
                    raise Problem("invalid_arguments", "--build-name 和 --allow-resize 仅适用于 SCML 动画输入", status=2)
                from .assets.animation import convert as converter
        else:
            from .assets.symbols import convert as converter
        operation = converter.pack if args.operation == "pack" else converter.unpack
        data, report["artifacts"], warnings = operation(args, binary)
        return data, warnings
    return assets.examine(
        args.file,
        build_file=args.build,
        details=getattr(args, "details", False),
        validating=args.area == "validate",
    )


def command_id(argv):
    """Return only known IDs, including when argument parsing itself fails."""
    if argv[:1] == ["--backend-root"]:
        argv = argv[2:]
    elif argv and argv[0].startswith("--backend-root="):
        argv = argv[1:]
    if argv[:1] == ["--version"]:
        return "version"
    for action in ACTIONS:
        parts = action.split(".")
        if argv[: len(parts)] == parts:
            return action
    return "assets" if argv[:1] == ["assets"] else "cli"


def main():
    argv = sys.argv[1:]
    as_json = argv[:1] == ["--json"]
    report = {
        "report_version": 1,
        "cli_version": __version__,
        "command": command_id(argv[1:] if as_json else argv),
        "passed": True,
        "code": "ok",
        "artifacts": [],
        "warnings": [],
    }
    try:
        try:
            args = parser().parse_args(argv)
            if args.command:
                parts = (args.command, getattr(args, "area", None), getattr(args, "operation", None))
                report["command"] = ".".join(part for part in parts if part)
            report["data"], report["warnings"] = execute(args, report)
        except HelpRequested as help_text:
            report["data"] = {"help": str(help_text)}
        except OSError as exc:
            raise Problem("input_unavailable", "文件读写或进程启动失败", status=2,
                          errno=exc.errno, winerror=getattr(exc, "winerror", None)) from None
        output = render(report, as_json)
        status = 0
    except Problem as problem:
        status = problem.status
        report.update(
            passed=False, code=problem.code, message=str(problem), data=problem.context, artifacts=[]
        )
        output = render(report, as_json)
    sys.stdout.buffer.write(output)
    return status
