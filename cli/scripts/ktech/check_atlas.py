"""Check ktools' existing minimap fixture in a temporary directory. No assets are shipped."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

CLI = Path(__file__).resolve().parents[2] / "bin/dst-toolbox"
run = Path(sys.argv[1]).resolve()
samples = run / "src/ktools/test/src"


def command(*args):
    proc = subprocess.run(
        [sys.executable, "-B", CLI, "--json", "--backend-root", run / "backend", "assets", *args],
        capture_output=True,
        check=False,
        timeout=90,
    )
    report = json.loads(proc.stdout)
    if proc.returncode or not report["passed"]:
        raise SystemExit(report["code"])
    return report["data"]


def mapping(folder):
    elements = json.loads((folder / "atlas.json").read_bytes())["elements"]
    return {entry["name"]: entry for entry in elements}


def compare(first, second):
    original, revised = mapping(first), mapping(second)
    assert original.keys() == revised.keys() and len(original) == 135
    errors = {"alpha": 0, "black": 0, "white": 0}
    for name, entry in original.items():
        with Image.open(first / entry["file"]) as a, Image.open(second / revised[name]["file"]) as b:
            assert a.size == b.size
            diff = ImageChops.difference(a.getchannel("A"), b.getchannel("A"))
            errors["alpha"] = max(errors["alpha"], diff.getextrema()[1])
            for color in ("black", "white"):
                bg = Image.new("RGBA", a.size, color)
                diff = ImageChops.difference(Image.alpha_composite(bg, a), Image.alpha_composite(bg, b))
                errors[color] = max(errors[color], *(hi for _, hi in diff.getextrema()))
    print("Repacked elements", len(revised), "max errors", errors)
    assert errors["alpha"] == 0 and max(errors.values()) <= 1


with tempfile.TemporaryDirectory() as temp:
    folder = Path(temp)
    first, second, packed = folder / "first", folder / "second", folder / "packed"
    page = samples / "minimap_data.xml"
    info = command("atlas", "unpack", page, "--out", first)
    assert info["uv_policy"] == "klei-half" and info["max_residual_px"] == 0
    command("tex", "unpack", samples / "minimap_atlas.tex", "--out", folder / "sheet.png")
    with Image.open(folder / "sheet.png") as image, Image.open(samples / "minimap_atlas.png") as ref:
        delta = ImageChops.difference(image, ref.convert("RGBA"))
        print("Decoded vs upstream PNG, channel MAE", ImageStat.Stat(delta).mean)
        assert max(ImageStat.Stat(delta).mean) < 0.01
        for item in mapping(first).values():
            with Image.open(first / item["file"]) as tile:
                assert tile.tobytes() == image.crop(item["box"]).tobytes()
    command("atlas", "pack", first, "--name", "review", "--out", packed, "--compression", "rgba")
    command("atlas", "unpack", packed / "review.xml", "--out", second)
    compare(first, second)
