"""Measure top-level Symbol pixels after one and two DXT5 rebuilds of a local ZIP."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageChops, ImageStat

CLI = Path(__file__).resolve().parents[1] / "bin/dst-toolbox"


def run(backend, operation, source, target):
    command = [sys.executable, "-B", CLI, "--json", "--backend-root", backend, "assets", "build"]
    args = [operation, source, "--out", target]
    if operation == "pack":
        args.extend(["--compression", "dxt5", "--strict"])
    result = subprocess.run(command + args, check=False, capture_output=True)
    report = json.loads(result.stdout)
    if result.returncode:
        raise SystemExit(f"{operation} failed ({report['code']})")
    return report["data"]


def animation(path):
    with ZipFile(path) as archive:
        return archive.read("anim.bin") if "anim.bin" in archive.namelist() else None


def frames(folder):
    doc = json.loads((folder / "build.json").read_bytes())
    return {
        (symbol["id"], frame["framenum"]): (
            symbol["name"],
            frame["duration"],
            frame["pivot_px"],
            frame["file"],
        )
        for symbol in doc["symbols"]
        for frame in symbol["frames"]
    }


def errors(a, b):
    def measure(x, y):
        diff = ImageStat.Stat(ImageChops.difference(x, y))
        return {
            "mae": round(sum(diff.mean) / len(diff.mean), 5),
            "max": max(hi for _, hi in diff.extrema),
        }

    with Image.open(a) as x, Image.open(b) as y:
        if x.size != y.size:
            raise ValueError("Symbol size changed")
        stats = {"alpha": measure(x.getchannel("A"), y.getchannel("A"))}
        for color in ("black", "white"):
            bg = Image.new("RGBA", x.size, color)
            stats[color] = measure(*(Image.alpha_composite(bg, im).convert("RGB") for im in (x, y)))
        return stats


def measure_package(backend, source, root):
    original = previous = root / "original"
    run(backend, "unpack", source, original)
    baseline = frames(original)
    anim = animation(source)
    for generation in (1, 2):
        archive = root / f"generation-{generation}.zip"
        current = root / f"generation-{generation}"
        data = run(backend, "pack", previous / "build.json", archive)
        run(backend, "unpack", archive, current)
        if animation(archive) != anim or frames(current) != baseline:
            raise ValueError("ANIM bytes or Symbol metadata changed")
        for (symbol, number), (_, _, _, file) in baseline.items():
            print(
                json.dumps(
                    {
                        "generation": generation,
                        "symbol_id": symbol,
                        "frame": number,
                        "bbox": data["bbox"]["status"],
                        "anim_preserved": data["anim_preserved"],
                        **errors(original / file, current / file),
                    }
                )
            )
        previous = current


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", type=Path)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        measure_package(args.backend.absolute(), args.source, Path(tmp))
