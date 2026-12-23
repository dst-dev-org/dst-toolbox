"""Print errors in 8-bit units for two generations relative to a fixed original."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

CLI = Path(__file__).resolve().parents[1] / "bin/dst-toolbox"
backend = Path(sys.argv[1]).resolve()


def measure(a, b):
    delta = ImageChops.difference(a, b)
    return {
        "mae": round(sum(ImageStat.Stat(delta).mean) / len(a.getbands()), 4),
        "max": max(hi for _, hi in ImageStat.Stat(delta).extrema),
    }


def composite(image, level):
    bg = Image.new("RGBA", image.size, (level, level, level, 255))
    return Image.alpha_composite(bg, image).convert("RGB")


def run(*args):
    subprocess.run(
        [sys.executable, "-B", CLI, "--json", "--backend-root", backend, "assets", "tex", *args],
        check=True,
        cwd=folder,
        stdout=subprocess.DEVNULL,
    )


original = Image.new("RGBA", (37, 23))
for y in range(23):
    for x in range(37):
        original.putpixel((x, y), (x * 7, y * 11, (x + y) * 4, (0, 32, 96, 128, 192, 255)[x // 7]))
with tempfile.TemporaryDirectory() as root:
    folder = Path(root)
    original.save(folder / "original.png")
    for fmt in ("rgba", "dxt5"):
        source = "original.png"
        for generation in (1, 2):
            stem = fmt + str(generation)
            run("pack", source, "--compression", fmt, "--out", stem + ".tex")
            source = stem + ".png"
            run("unpack", stem + ".tex", "--out", source)
            with Image.open(folder / source) as decoded:
                result = {"alpha": measure(original.getchannel("A"), decoded.getchannel("A"))}
                for key, level in (("black", 0), ("white", 255)):
                    result[key] = measure(composite(original, level), composite(decoded, level))
                print(stem, json.dumps(result))
