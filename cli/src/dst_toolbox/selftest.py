"""Run the shipped examples in scratch space and optionally exchange flat evidence."""

import hashlib
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory

from PIL import Image

from . import __version__
from .assets import texture
from .assets.json_fields import unique_fields
from .assets.files import is_link, publish, read_bytes, staging
from .errors import Problem
from .selftest_contract import FILES, TRACKS


RGBA = ("--compression", "rgba")


def check(condition, step, **details):
    if not condition:
        raise Problem("selftest_mismatch", "自检结果不一致", step=step, **details)


def pixels(path):
    image = texture.png_image(read_bytes(path))
    digest = hashlib.sha256()
    for color in ("black", "white"):
        background = Image.new("RGBA", image.size, color)
        digest.update(Image.alpha_composite(background, image).tobytes())
    return [*image.size, digest.hexdigest()]


def reference(folder, work):
    # Read a bounded snapshot. Never follow a filename supplied by a report.
    if is_link(folder) or not folder.is_dir():
        raise Problem("reference_missing", "需要自检生成的完整目录", status=2)
    dest = work / "peer"
    dest.mkdir()
    try:
        doc = json.loads(read_bytes(folder / "report.json", 65536), object_pairs_hook=unique_fields)
        check(type(doc["schema"]) is int and doc["schema"] == 1 and doc["cli_version"] == __version__, "reference_version")
        for name in FILES:
            content = read_bytes(folder / name, 4 * 1024 * 1024)
            check(hashlib.sha256(content).hexdigest() == doc["files"][name], "reference_integrity", file=name)
            (dest / name).write_bytes(content)
    except Problem as exc:
        if exc.code != "invalid_manifest":
            raise
        raise Problem("invalid_reference", "自检报告包含重复字段") from None
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Problem("invalid_reference", "自检报告不完整或格式错误") from None
    return dest


def exercise(work, call, peer):
    examples = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parents[2]) / "examples"
    scml = examples / "scml"
    art = scml / "art"
    if not (scml / "rig.scml").is_file():
        raise Problem("missing_examples", "自检需要完整示例目录", status=2)
    folder = work / "evidence"
    folder.mkdir()
    checks = []

    def compare(a, b, step, expected):
        delta = call("anim", "diff", a, b, "--out", work / step)
        check(delta["compared_frames"] == expected and not delta["first_difference"]
              and not any(track["changes"] for track in delta["tracks"]),
              step, first_difference=delta["first_difference"], max_abs_delta=delta["max_abs_delta"])
        checks.append(step)

    call("tex", "pack", art / "body.png", *RGBA, "--out", work / "icon.tex")
    call("tex", "unpack", work / "icon.tex", "--out", folder / "icon.png")
    check(pixels(folder / "icon.png") == pixels(art / "body.png"), "texture")
    checks.append("texture")

    # A constant red BC3 block is exactly representable. Keep lossy gradients in QA.
    block = work / "block.png"
    Image.new("RGBA", (4, 4), "red").save(block)
    call("tex", "pack", block, "--compression", "dxt5", "--out", work / "block.tex")
    call("tex", "unpack", work / "block.tex", "--out", work / "decoded.png")
    check(pixels(block) == pixels(work / "decoded.png"), "dxt5")
    checks.append("dxt5")
    mod = work / "mod"
    mod.mkdir()
    (mod / "icon.tex").write_bytes(read_bytes(work / "icon.tex"))
    (mod / "modmain.lua").write_text('Asset("IMAGE", "icon.tex")', encoding="utf-8")
    audit = call("audit", mod, "--strict-local")
    check(audit["calls"] == 1 and audit["issue_count"] == 0 and audit["sources"][0]["hits"] == 1, "lua")
    checks.append("lua")

    call("atlas", "pack", art, "--name", "icons", *RGBA, "--out", work / "atlas")
    for name in ("icons.xml", "icons.tex"):
        (work / "atlas" / name).rename(folder / name)
    for prefix, source in (("local", folder), ("peer", peer)):
        if source is None:
            continue
        out = work / (prefix + "-images")
        call("atlas", "unpack", source / "icons.xml", "--out", out)
        for name in ("spark.png", "body.png"):
            check(pixels(out / name) == pixels(art / name), prefix + "_atlas", file=name)
        checks.append(prefix + "_atlas")

    for name, count in TRACKS:
        package = folder / (name + ".zip")
        result = call("anim", "pack", scml / (name + ".scml"), *RGBA, "--out", package)
        check(result["playback_frame_count"] == count, name + "_frames")
        for prefix, source in (("local", folder), ("peer", peer)):
            if source is None:
                continue
            original = source / package.name
            label = prefix + "-" + name
            project = work / label
            if source == peer:
                compare(package, original, "compare-" + name, count)
            edit = call("anim", "unpack", original, "--strict", "--out", project)
            check(edit["status"] == "verified" and edit["checked_frames"] == count, label)
            rebuilt = work / (label + ".zip")
            call("anim", "pack", project / edit["project"], *RGBA, "--out", rebuilt)
            compare(package, rebuilt, label + "-roundtrip", count)

    swap = work / "swap.zip"
    call("anim", "pack", examples / "animation/swap_crystal.json", *RGBA, "--out", swap)
    call("build", "replace", folder / "demo.zip", "--override", f"body={swap}:swap_crystal",
         "--out", folder / "equipped.zip")
    delta = call("anim", "diff", folder / "demo.zip", folder / "equipped.zip", "--out", work / "skin")
    check(delta["anim_preserved"] and delta["changed_pixels"] > 0, "replace")
    checks.append("replace")
    call("anim", "render", folder / "demo.zip", "--animation", "idle", "--bank", "demo_bank",
         "--facing", "down", "--frame", 1, "--out", folder / "frame.png")
    check(texture.png_image(read_bytes(folder / "frame.png")).size == (52, 53), "render")
    checks.append("render")
    if peer:
        compare(folder / "equipped.zip", peer / "equipped.zip", "compare-equipped", 2)
        for name in ("icon.png", "frame.png"):
            check(pixels(folder / name) == pixels(peer / name), "peer_pixels", file=name)
        checks.append("peer_pixels")
    result = {"kind": "selftest", "schema": 1, "cli_version": __version__, "checks": checks,
              "platform": platform.system(), "machine": platform.machine(), "matched": True if peer else None,
              "files": {name: hashlib.sha256(read_bytes(folder / name)).hexdigest() for name in FILES}}
    (folder / "report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return folder, result


def run(args, execute):
    if args.out == "" or args.compare == "":
        raise Problem("invalid_arguments", "自检目录名不能为空", status=2)
    warnings = []

    def call(*values):
        try:
            data, notes = execute(values)
        except Problem as exc:
            exc.context.update(operation="audit" if values[0] == "audit" else ".".join(values[:2]))
            raise
        warnings.extend(notes)
        return data

    target = Path(args.out) if args.out else None
    with (staging(target) if target else TemporaryDirectory()) as temp:
        work = Path(temp)
        peer = reference(Path(args.compare), work) if args.compare else None
        folder, result = exercise(work, call, peer)
        return result, publish(folder, target) if target else [], list(dict.fromkeys(warnings))
