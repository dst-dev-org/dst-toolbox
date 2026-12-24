"""Thirty-one extra synthetic Windows QA calls with measured texture losses."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

from PIL import Image, ImageChops, ImageStat

CLI = Path(__file__).resolve().parents[2]
ENTRY = CLI / "bin" / "dst-toolbox"
sys.path.insert(0, str(CLI / "src"))
from dst_toolbox import __version__

# (mean absolute error, max) for the fixed patterns below, not general image quality targets.
# The 33x19 Windows DXT5 baseline was (5.05,19), (4.42,24), (7.07,40).
LIMITS = {
    "rgba": {"alpha": (0, 0), "black": (1, 1), "white": (1, 1)},
    "dxt5": {"alpha": (6, 20), "black": (5, 26), "white": (8, 42)},
}


def check_metrics(compression, metrics):
    for channel, (mae, maximum) in LIMITS[compression].items():
        actual = metrics[channel]
        if not (0 <= actual["mae"] <= mae and 0 <= actual["max"] <= maximum):
            raise AssertionError(f"{compression} {channel} {actual} exceeds MAE {mae} or max {maximum}")


def metric(a, b):
    diff = ImageChops.difference(a, b)
    extrema = diff.getextrema()
    if isinstance(extrema[0], tuple):
        maximum = max(high for _, high in extrema)
    else:
        maximum = extrema[1]
    return {"mae": round(sum(ImageStat.Stat(diff).mean) / len(a.getbands()), 5), "max": maximum}


def texture_metrics(original, decoded):
    result = {"alpha": metric(original.getchannel("A"), decoded.getchannel("A"))}
    for color in (0, 255):
        bg = Image.new("RGBA", original.size, (color, color, color, 255))
        result["black" if color == 0 else "white"] = metric(
            Image.alpha_composite(bg, original).convert("RGB"),
            Image.alpha_composite(bg, decoded).convert("RGB"),
        )
    return result


def run(backend, report_path):
    if not __debug__:
        raise SystemExit("Run QA without -O")
    backend = Path(backend).resolve()
    report_path = Path(report_path).resolve()
    if report_path.exists():
        raise SystemExit("report target already exists")
    started = time.monotonic()
    checks, measurements = [], {}
    with tempfile.TemporaryDirectory(prefix="Windows QA 中文, ") as temporary:
        root = Path(temporary)
        work = root / "work"
        work.mkdir()

        def call(*args, status=0, code="ok", backend_root=backend):
            cmd = [sys.executable, "-B", str(ENTRY), "--json", "--backend-root", str(backend_root),
                   *(str(arg) for arg in args)]
            result = subprocess.run(cmd, cwd=work, capture_output=True, timeout=90)
            assert not result.stderr and result.stdout.count(b"\n") == 1, (args, result.stderr[:200])
            payload = json.loads(result.stdout.decode("utf-8"))
            assert result.returncode == status and payload["passed"] == (status == 0), (args, payload)
            assert payload["report_version"] == 1 and payload["cli_version"] == __version__
            assert payload["code"] == code, (args, payload)
            if status:
                assert not payload["artifacts"], (args, payload)
            checks.append({"command": payload["command"], "status": status, "code": payload["code"]})
            return payload["data"]

        # 1-3: identity and dependency diagnostics.
        assert call("--version")["version"] == __version__
        assert "assets.anim.unpack" in call("capabilities")["actions"]
        assert call("doctor", "--for", "assets.tex.pack")["available"] is True

        # 4-10: RGBA, DXT5, odd dimensions, mip counts and overwrite rejection.
        def make(size, offset):
            w, h = size
            image = Image.new("RGBA", size)
            for y in range(h):
                for x in range(w):
                    alpha = (0, 1, 32, 96, 128, 192, 255)[(x + y + offset) % 7]
                    image.putpixel((x, y), ((x * 7 + offset) % 256, (y * 11 + offset) % 256,
                                            (x + y) * 4 % 256, alpha))
            return image

        rgba = make((27, 13), 0)
        rgba.save(work / "rgba.png")
        data = call("assets", "tex", "pack", "rgba.png", "--out", "rgba.tex", "--compression", "rgba")
        assert (data["width"], data["height"], data["mip_count"], data["format"]) == (27, 13, 5, "RGBA")
        call("assets", "tex", "unpack", "rgba.tex", "--out", "rgba-decoded.png")
        with Image.open(work / "rgba-decoded.png") as decoded:
            measurements["rgba"] = texture_metrics(rgba, decoded.convert("RGBA"))
        check_metrics("rgba", measurements["rgba"])

        dxt = make((33, 19), 3)
        dxt.save(work / "dxt.png")
        data = call("assets", "tex", "pack", "dxt.png", "--out", "dxt.tex", "--compression", "dxt5")
        assert (data["width"], data["height"], data["mip_count"], data["format"]) == (33, 19, 6, "DXT5")
        call("assets", "tex", "unpack", "dxt.tex", "--out", "dxt-decoded.png")
        with Image.open(work / "dxt-decoded.png") as decoded:
            measurements["dxt5"] = texture_metrics(dxt, decoded.convert("RGBA"))
        check_metrics("dxt5", measurements["dxt5"])

        data = call("assets", "tex", "pack", "rgba.png", "--out", "single.tex", "--compression", "rgba",
                    "--no-mipmaps")
        assert data["mip_count"] == 1
        call("assets", "tex", "unpack", "single.tex", "--out", "single.png")
        before = (work / "rgba.tex").read_bytes()
        call("assets", "tex", "pack", "rgba.png", "--out", "rgba.tex", "--compression", "rgba",
             status=2, code="output_exists")
        assert (work / "rgba.tex").read_bytes() == before

        # 11-14: atlas with spaces/Chinese names, mixed sizes and XML roundtrip.
        art = work / "atlas_input"
        art.mkdir()
        for name, size, color in (("blue.png", (7, 5), "blue"), ("红, 色.png", (1, 3), "red"),
                                  ("dot.png", (1, 1), "yellow")):
            Image.new("RGBA", size, color).save(art / name)
        data = call("assets", "atlas", "pack", art, "--name", "icons", "--out", "atlas",
                    "--compression", "rgba", "--uv-policy", "klei-half")
        assert len(data["elements"]) == 3
        if "element_count" in data:
            assert data["element_count"] == 3
        info = call("assets", "atlas", "inspect", "atlas/icons.xml")
        assert info["detected_policy"] == "klei-half" and len(info["elements"]) == 3
        call("assets", "atlas", "unpack", "atlas/icons.xml", "--out", "atlas-edit")
        data = call("assets", "atlas", "pack", "atlas-edit", "--name", "again", "--out", "atlas-again",
                    "--compression", "rgba")
        assert len(data["elements"]) == 3

        # 15-22: JSON animation, pure Build, skin edit, and preserved anim.bin.
        call("assets", "anim", "pack", CLI / "examples/animation/crystal.json", "--out", "crystal.zip",
             "--compression", "rgba")
        call("assets", "validate", "crystal.zip")
        call("assets", "build", "unpack", "crystal.zip", "--out", "skin")
        plain = call("assets", "build", "pack", "skin/build.json", "--out", "plain.zip", "--strict",
                     "--compression", "rgba")
        assert plain["anim_preserved"] is True
        manifest = json.loads((work / "skin/build.json").read_bytes())
        png = work / "skin" / manifest["symbols"][0]["frames"][0]["file"]
        with Image.open(png) as source:
            changed = source.convert("RGBA")
        color = (34, 55, 88, 255)
        changed.putpixel((1, 1), color)
        changed.save(png)
        edited = call("assets", "build", "pack", "skin/build.json", "--out", "skin.zip", "--strict",
                      "--compression", "rgba")
        assert edited["anim_preserved"] is True and edited["edits"]
        call("assets", "build", "unpack", "skin.zip", "--out", "after")
        after_doc = json.loads((work / "after/build.json").read_bytes())
        with Image.open(work / "after" / after_doc["symbols"][0]["frames"][0]["file"]) as decoded:
            assert decoded.convert("RGBA").getpixel((1, 1)) == color
        with ZipFile(work / "crystal.zip") as a, ZipFile(work / "plain.zip") as b, ZipFile(work / "skin.zip") as c:
            original_anim = a.read("anim.bin")
            assert original_anim == b.read("anim.bin") == c.read("anim.bin")
            measurements["skin_anim_preserved"] = True
        call("assets", "anim", "pack", CLI / "examples/animation/swap_crystal.json", "--out", "swap.zip",
             "--compression", "rgba")
        call("assets", "validate", "swap.zip")
        with ZipFile(work / "swap.zip") as swap:
            assert "anim.bin" not in swap.namelist()

        # 23-29: SCML demo (2 frames) and rig (24 frames), strict roundtrips.
        data = call("assets", "anim", "pack", CLI / "examples/scml/demo.scml", "--out", "demo.zip",
                    "--compression", "rgba")
        assert data["playback_frame_count"] == 2
        data = call("assets", "anim", "unpack", "demo.zip", "--out", "demo", "--strict")
        assert data["status"] == "verified" and data["checked_frames"] == 2 and data["losses"] == []
        call("assets", "anim", "pack", "demo/demo.scml", "--out", "demo-back.zip", "--compression", "rgba")
        call("assets", "validate", "demo-back.zip")
        data = call("assets", "anim", "pack", CLI / "examples/scml/rig.scml", "--out", "rig.zip",
                    "--compression", "rgba")
        assert data["playback_frame_count"] == 24
        data = call("assets", "anim", "unpack", "rig.zip", "--out", "rig", "--strict")
        assert data["status"] == "verified" and data["checked_frames"] == 24 and data["losses"] == []
        call("assets", "validate", "rig.zip")

        # 30-31: confirmed invalid input (exit 1) and unavailable backend (exit 2).
        (work / "invalid.tex").write_bytes(b"KTEX")
        call("assets", "validate", "invalid.tex", status=1, code="truncated")
        call("doctor", "--for", "assets.tex.pack", status=2, code="backend_unavailable",
             backend_root=root / "missing-backend")

    assert len(checks) == 31, len(checks)
    result = {"version": 1, "kind": "qa", "calls": len(checks), "checks": checks,
              "texture": measurements, "skin_anim_preserved": True,
              "elapsed_seconds": round(time.monotonic() - started, 3)}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"{len(checks)} QA calls passed; texture metrics written to {report_path}")


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2])
