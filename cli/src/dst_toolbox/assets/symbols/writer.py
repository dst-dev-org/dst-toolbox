"""BILD v6 serialization and deterministic, bounded multi-page layout."""

import struct
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from ...errors import Problem, limit
from .. import texture
from ..atlas import layout
from ..files import read_bytes
from .mesh import vertices_for
from .regions import image_regions

MAX_PAGES = 16


def pages(entries):
    """Try one page first. On overflow, bisect the area-sorted inputs and fit each half afresh."""
    pending = [list(entries)]
    while pending:
        group = pending.pop()
        try:
            size = layout.arrange(group)
        except Problem as exc:
            if exc.code != "atlas_too_large" or len(group) < 2:
                raise
            mid = len(group) // 2
            pending.extend((group[mid:], group[:mid]))
        else:
            yield group, size


def render(entries, stage, binary, options):
    payloads = {}
    for page, (group, size) in enumerate(pages(entries)):
        limit(page + 1, MAX_PAGES, "build_pages")
        work = stage / f"page{page}"
        work.mkdir()
        images = layout.mip_chain(group, size, options.no_mipmaps)
        tex, _ = texture.encode(images, work, binary, options)
        payloads[f"atlas-{page}.tex"] = read_bytes(tex)
        for item in group:
            item.update(page=page, page_size=size)
    return payloads


def binary_build(build, filenames, entries):
    """Keep unsigned IDs even when there is no name table entry."""
    stream = BytesIO()

    def write(fmt, *values):
        stream.write(struct.pack("<" + fmt, *values))

    def string(text):
        raw = text.encode("utf-8")
        write("I", len(raw))
        stream.write(raw)

    write("4sIII", b"BILD", 6, len(build["symbols"]), len(entries))
    string(build["name"])
    write("I", len(filenames))
    for name in filenames:
        string(name)
    vertices = []
    for symbol in sorted(build["symbols"], key=lambda s: s["id"]):
        write("II", symbol["id"], len(symbol["frames"]))
        for frame in symbol["frames"]:
            item = entries[symbol["id"], frame["framenum"]]
            start = len(vertices)
            regions = image_regions(item["image"])
            if not regions:
                raise Problem(
                    "unsupported_mesh",
                    "全透明图片无法确认有效网格",
                    status=2,
                    reason="empty_mesh",
                    symbol_id=symbol["id"],
                    frame=frame["framenum"],
                )
            item["regions"] = regions
            vertices.extend(vertices_for(frame, item["box"], item["page"], item["page_size"], regions))
            limit(len(vertices), 100000, "detail_vertices")
            write(
                "II4fII",
                frame["framenum"],
                frame["duration"],
                frame["x"],
                frame["y"],
                frame["w"],
                frame["h"],
                start,
                len(vertices) - start,
            )
    write("I", len(vertices))
    for v in vertices:
        write("6f", *v)
    write("I", len(build["names"]))
    for key, name in sorted(build["names"].items()):
        write("I", key)
        string(name)
    return stream.getvalue()


def write_zip(path, payloads):
    with ZipFile(path, "x", compression=ZIP_DEFLATED, allowZip64=False) as output:
        for name, raw in sorted(payloads.items()):
            entry = ZipInfo(name)  # fixed timestamp
            entry.external_attr = 0o100644 << 16
            # Solid RGBA pages can exceed the input expansion limit at level 6.
            output.writestr(entry, raw, compress_type=ZIP_DEFLATED, compresslevel=1)
