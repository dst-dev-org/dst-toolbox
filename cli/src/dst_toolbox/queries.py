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
                raise Problem("missing_query_tools", "查询需要完整工具仓或目录包", status=2)
            sys.path[:0] = [str(tools), str(tools / mode)]
        import dst_paths
        if wiki:
            import query_wiki
            return dst_paths, query_wiki
        import source_index
        return dst_paths, source_index
    except ImportError:
        raise Problem("missing_query_tools", "检查旧查询模块和 Wiki 所需的 PyYAML", status=2) from None
    finally:
        sys.path[:] = original


def run(args):
    wiki = args.command == "wiki"
    paths, tool = modules(wiki)
    if not (2048 if wiki else 1024) <= args.max_bytes <= (1024 * 1024 if wiki else 64000):
        raise Problem("invalid_arguments", "查询报告字节预算超出范围", status=2)
    try:
        if wiki:
            args.mode = args.area
            args.wiki_root = paths.knowledge_root(args.knowledge_root) / "wiki"
            if args.mode == "search":
                if args.kind is not None and args.kind not in tool.page.TYPE_DIRECTORIES:
                    raise Problem("invalid_arguments", "未知页面类型", status=2)
                args.index = args.index or args.wiki_root.parent / "output/wiki/index.json"
                if not args.index.is_file():
                    raise Problem("index_missing", "未找到 Wiki 索引，不自动创建", status=2, native_exit=2)
            try:
                rendered, status = tool.request(args)
            except tool.page.yaml.YAMLError:
                raise Problem("invalid_metadata", "Wiki 页头无法解析", status=2, native_exit=2) from None
            native = json.loads(rendered)
        else:
            root = paths.source_root(args.source_root, args.knowledge_root)
            if not root.is_dir():
                raise Problem("source_missing", "需要源码目录", status=2)
            if not (args.snapshot_root / "source-index/index.json").is_file():
                raise Problem("index_missing", "未找到源码索引，不自动创建", status=2, native_exit=2)
            native = tool.query(args.snapshot_root, root, args.category, args.key, limit=args.limit,
                                path=args.path, kind=args.kind, max_bytes=args.max_bytes)
            status = int(native.get("status") == "stale")
        # Reject malformed non-finite values or invalid Unicode before emitting JSON.
        json.dumps(native, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (OSError, TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError, OverflowError):
        raise Problem("query_failed", "核对查询参数、知识根、章节或索引完整性", status=2, native_exit=2) from None
    data = {"native_report": native, "native_exit": status}
    if status:
        raise Problem("index_stale", "索引已过期，不能据此判断无匹配", status=2, **data)
    return data, ["truncated"] if native.get("truncated") else []
