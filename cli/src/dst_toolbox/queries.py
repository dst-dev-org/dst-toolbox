"""Read-only adapters for the original source and Wiki reports."""

import json
from pathlib import Path
import sys

from .errors import Problem


def register(commands):
    for area, operations in (("wiki", ("read", "search")), ("source", ("query",))):
        group = commands.add_parser(area, help="查询已有知识页" if area == "wiki" else "查询已有源码索引")
        sub = group.add_subparsers(dest="area", required=True)
        for mode in operations:
            cmd = sub.add_parser(mode)
            cmd.add_argument("--knowledge-root", type=Path, metavar="ABS")
            cmd.add_argument("--max-bytes", type=int, default=16000)
            if area == "wiki":
                cmd.add_argument("--build")
            if mode == "read":
                cmd.add_argument("targets", nargs="+", metavar="PAGE#CHAPTER")
                continue
            cmd.add_argument("--path")
            cmd.add_argument("--limit", type=int, default=5)
            if mode == "search":
                cmd.add_argument("goals", nargs="+")
                cmd.add_argument("--index", type=Path)
                cmd.add_argument("--type", dest="kind")
                cmd.add_argument("--history", action="store_true")
            else:
                cmd.add_argument("category", choices=("definition", "call", "component", "event", "prefab", "target"))
                cmd.add_argument("key")
                cmd.add_argument("--source-root", type=Path)
                cmd.add_argument("--snapshot-root", type=Path, required=True)
                cmd.add_argument("--kind")


def modules(wiki):
    # Only use the trusted repository's code or the modules frozen at build time.
    # Never import Python modules from the supplied knowledge directory.
    original = sys.path[:]
    try:
        if not getattr(sys, "frozen", False):
            tools = Path(__file__).resolve().parents[3] / "scripts/tools"
            mode = "wiki" if wiki else "source"
            if not (tools / mode).is_dir():
                raise Problem("missing_query_tools", "查询需要完整工具仓或目录包", status=2, available=False)
            sys.path[:0] = [str(tools), str(tools / mode)]
        import dst_paths
        if wiki:
            import query_wiki
            return dst_paths, query_wiki
        import source_index
        return dst_paths, source_index
    except ImportError:
        raise Problem("missing_query_tools", "检查旧查询模块和 Wiki 所需的 PyYAML", status=2,
                      available=False) from None
    finally:
        sys.path[:] = original


def validate(args, tool):
    if args.command == "wiki":
        if not 2048 <= args.max_bytes <= 1024 * 1024:
            raise Problem("invalid_arguments", "Wiki --max-bytes 范围为 2048–1048576", status=2)
        if args.area == "read":
            if not 1 <= len(args.targets) <= 5:
                raise Problem("invalid_arguments", "一次可读取 1–5 个章节", status=2)
            if any(not t.partition("#")[0] or not t.partition("#")[2] for t in args.targets):
                raise Problem("invalid_arguments", "每个目标均需提供 PAGE#CHAPTER", status=2)
        elif not 1 <= args.limit <= 50 or not 1 <= len(args.goals) <= 10:
            raise Problem("invalid_arguments", "Wiki --limit 范围为 1–50，查询目标为 1–10 个", status=2)
        elif args.kind is not None and args.kind not in tool.page.TYPE_DIRECTORIES:
            raise Problem("invalid_arguments", "未知页面类型", status=2)
    else:
        if not 1024 <= args.max_bytes <= 64000 or not 1 <= args.limit <= 20:
            raise Problem("invalid_arguments", "源码 --max-bytes 范围为 1024–64000，--limit 范围为 1–20", status=2)
        if len(args.key) > 512 or len(args.path or "") > 512:
            raise Problem("invalid_arguments", "源码查询键与 --path 分别最多 512 字符", status=2)


def resolve_root(args, paths):
    try:
        if args.command == "source":
            return paths.source_root(args.source_root, args.knowledge_root)
        return paths.knowledge_root(args.knowledge_root)
    except (ValueError, TypeError, AttributeError, RecursionError) as error:
        if str(error).startswith("specify --knowledge-root"):
            raise Problem("config_missing", "请指定 --knowledge-root 或配置 ~/.dst-wiki/config.json",
                          status=2) from None
        raise Problem("invalid_knowledge_root", "核对知识根绝对路径、导航文件及配置格式", status=2) from None


# Legacy functions raise ValueError with a path-bearing message. Map only known
# prefixes to stable diagnostics and never forward the original text.
READ_ERRORS = (
    ("unsafe Wiki path:", "invalid_arguments", "需要知识根内的相对页面路径"),
    ("not a knowledge/navigation page:", "page_missing", "知识页或导航页不存在"),
    ("missing chapter:", "chapter_missing", "找不到章节，请核对标题或锚点"),
    ("ambiguous chapter:", "chapter_ambiguous", "章节重名，请指定带后缀的唯一锚点"),
    ("missing validation boundary:", "invalid_metadata", "知识页缺少验证边界章节"),
    ("page changed during read", "page_changed", "读取期间页面发生变化，请重试"),
)


def native_query(args, tool, root):
    if args.command == "wiki":
        args.mode = args.area
        args.wiki_root = root / "wiki"
        if args.mode == "search":
            args.index = args.index or root / "output/wiki/index.json"
            if not args.index.is_file():
                raise Problem("index_missing", "未找到 Wiki 索引，不自动创建", status=2, native_exit=2)
        try:
            rendered, status = tool.request(args)
        except tool.page.yaml.YAMLError:
            raise Problem("invalid_metadata", "Wiki 页头无法解析", status=2, native_exit=2) from None
        return json.loads(rendered), status

    if not root.is_dir():
        raise Problem("source_missing", "需要源码目录", status=2)
    if not (args.snapshot_root / "source-index/index.json").is_file():
        raise Problem("index_missing", "未找到源码索引，不自动创建", status=2, native_exit=2)
    native = tool.query(args.snapshot_root, root, args.category, args.key, limit=args.limit,
                        path=args.path, kind=args.kind, max_bytes=args.max_bytes)
    return native, int(native.get("status") == "stale")


def run(args):
    paths, tool = modules(args.command == "wiki")
    validate(args, tool)
    root = resolve_root(args, paths)
    try:
        native, status = native_query(args, tool, root)
    except FileNotFoundError:
        if args.area == "read":
            raise Problem("page_missing", "知识页或导航页不存在", status=2, native_exit=2) from None
        raise Problem("index_incomplete", "缺少索引依赖的文件，请重新生成完整索引",
                      status=2, native_exit=2) from None
    except ValueError as error:
        if str(error).startswith(("budget too small", "status envelope exceeds")):
            raise Problem("invalid_arguments", "请提高 --max-bytes 或缩小查询范围", status=2) from None
        if args.area == "read":
            for prefix, code, message in READ_ERRORS:
                if str(error).startswith(prefix):
                    raise Problem(code, message, status=2, native_exit=2) from None
            raise Problem("invalid_metadata", "核对页面编码及 YAML 页头", status=2, native_exit=2) from None
        raise Problem("invalid_index", "核对索引版本、格式和内容完整性", status=2, native_exit=2) from None
    except (TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError) as error:
        # A malformed nested record and a producer/consumer bug can look alike.
        raise Problem("query_schema_error", "核对索引或页头结构与查询工具兼容性", status=2,
                      native_exit=2, exception=type(error).__name__) from None

    try:
        json.dumps(native, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise Problem("invalid_query_report", "查询报告不符合 UTF-8 JSON 格式", status=2) from None
    data = {"native_report": native, "native_exit": status}
    if status:
        raise Problem("index_stale", "索引已过期，不能据此判断无匹配", status=2, **data)
    return data, ["truncated"] if native.get("truncated") else []
