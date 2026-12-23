"""Small independent fixtures. All integers, float fields and lengths are little endian."""

from io import BytesIO
from struct import pack
from zipfile import ZIP_DEFLATED, ZipFile

BLADE = 3515115480
GLOW = 3990594317
HERO = 418580474
HAND = 385272047
HIT = 866084531
PAGE = "atlas-0.tex"


def string(value):
    return pack("<I", len(value)) + value


def names(entries):
    return pack("<I", len(entries)) + b"".join(
        pack("<I", key) + string(value) for key, value in entries
    )


def anim(frame=1, table=True):
    header = pack("<4s5I", b"ANIM", 4, 2, 1, 1, 1)
    action = string(b"idle") + pack("<BIfI", 8, HERO, 30, 1)
    bounds = pack("<4fIII", 3, -2, 5, 3, 1, HIT, 2)
    first = pack("<III7f", BLADE, frame, HAND, 1, 0, 0, 1, -3, 4, 0.25)
    second = pack("<III7f", BLADE, 0, GLOW, 0, -1, 1, 0, 5, 6, -0.5)
    lookup = names([(HERO, b"hero"), (HIT, b"hit"), (BLADE, b"blade"),
                    (HAND, b"hand"), (GLOW, b"glow")])
    return header + action + bounds + first + second + (lookup if table else b"")


def build(symbol=BLADE, intervals=((0, 2),), start=0, page=0, filename=PAGE):
    header = pack("<4sIII", b"BILD", 6, 1, len(intervals)) + string(b"sword")
    atlas = pack("<I", 1) + string(filename.encode())
    frames = b"".join(pack("<II4fII", n, d, 1, -2, 5, 3, start + i * 6, 6)
                      for i, (n, d) in enumerate(intervals))
    quad = b"".join(pack("<6f", x*5, y*3, 0, x, 1-y, page)
                    for x, y in [(0, 0), (1, 0), (0, 1), (1, 0), (1, 1), (0, 1)])
    return (header + atlas + pack("<II", symbol, len(intervals)) + frames
            + pack("<I", 6*len(intervals)) + quad*len(intervals)
            + names([(symbol, b"blade" if symbol == BLADE else b"glow")]))


def tex(rgba=False):
    # 5x3 and 2x1. Headers precede the two payloads.
    fields = 0xFFFC4200 | (0x40 if rgba else 0x20)
    sizes = (20, 60, 8, 8) if rgba else (32, 32, 16, 16)
    a, b, c, d = sizes
    return (pack("<4sI", b"KTEX", fields) + pack("<HHHI", 5, 3, a, b)
            + pack("<HHHI", 2, 1, c, d) + bytes(b+d))


def archive(entries, compression=ZIP_DEFLATED):
    stream = BytesIO()
    with ZipFile(stream, "w", compression) as z:
        for key, value in entries.items():
            z.writestr(key, value)
    return stream.getvalue()


def complete():
    return archive({"anim.bin": anim(), "build.bin": build(), PAGE: tex()})
