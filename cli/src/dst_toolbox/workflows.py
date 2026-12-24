"""Asset workflow commands that do not require texture conversion."""

from .assets.anim import DIRECTIONS


def scan_commands(sub):
    audit = sub.add_parser("audit", help="静态检查模组美术资源和 Lua 字面引用")
    audit.add_argument("file", metavar="MOD")
    audit.add_argument("--extra-mod", metavar="DIR", action="append", default=[],
                       help="补充参照模组的资源，可重复，不扫描其 Lua")
    audit.add_argument("--vanilla-manifest", metavar="FILE", help="原版资源参照清单（JSON v1）")
    audit.add_argument("--strict-local", action="store_true", help="未在本地或指定参照中找到的静态引用视为错误")
    catalog = sub.add_parser("catalog", help="列出和检索本地美术资源")
    catalog.add_argument("file", metavar="DIR")
    catalog.add_argument("--kind", choices=("anim", "build", "combined", "atlas", "texture"))
    catalog.add_argument("--query", default="")
    catalog.add_argument("--offset", type=int, default=0)
    catalog.add_argument("--limit", type=int, default=100)
    return audit


def image_command(sub):
    image = sub.add_parser("image", help="缩放、镜像并输出透明 PNG")
    image.add_argument("file", metavar="PNG")
    image.add_argument("--out", required=True)
    size = image.add_mutually_exclusive_group(required=True)
    size.add_argument("--size", metavar="WIDTHxHEIGHT")
    size.add_argument("--preset", choices=("inventory", "map", "portrait"))
    image.add_argument("--fit", choices=("contain", "cover"), default="contain")
    image.add_argument("--padding", type=int, default=0)
    for switch in ("trim", "flip-x", "flip-y", "nearest"):
        image.add_argument("--" + switch, action="store_true")


def edit_command(ops):
    edit = ops.add_parser("edit", help="调整采样动画轨道或共享 Symbol 枢轴")
    edit.add_argument("file", metavar="ZIP")
    edit.add_argument("--out", required=True)
    edit.add_argument("--animation")
    edit.add_argument("--bank")
    edit.add_argument("--facing", choices=DIRECTIONS)
    edit.add_argument("--rename")
    edit.add_argument("--fps", type=float)
    edit.add_argument("--scale", type=float)
    edit.add_argument("--translate", type=float, nargs=2, metavar=("X", "Y"))
    edit.add_argument("--hide-layer", action="append", default=[])
    edit.add_argument("--pivot", nargs=3, metavar=("SYMBOL", "X", "Y"))
