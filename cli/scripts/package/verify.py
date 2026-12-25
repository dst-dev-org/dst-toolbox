"""Check a trusted candidate archive in a new, isolated directory, using only synthetic inputs."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

from PIL import Image, ImageChops

import package_notices
import python_source
import runtime_notices
from bundle import (
    ARCHIVE_ROOT, ARCHIVE_SUFFIX, CLI_NAME, CLI_ROOT, NATIVE_NOTICES, PLATFORM, STEM, TOOLS, WINDOWS,
    __version__, binary_name, check_native, digest, inventory,
)


def members(path):
    with ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist()}


def isolated_env(run):
    home = str(run / "home")
    tmp = str(run / "tmp")
    if WINDOWS:
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        return {
            "SystemRoot": system_root,
            "WINDIR": os.environ.get("WINDIR", system_root),
            "HOME": home,
            "USERPROFILE": home,
            "TEMP": tmp,
            "TMP": tmp,
            "LANG": "en_US.UTF-8",
        }
    return {"HOME": home, "TMPDIR": tmp, "PATH": "", "LANG": "en_US.UTF-8"}


def make_read_only(root, saved):
    for path in [*root.rglob("*"), root]:
        if path.is_symlink():
            continue
        mode = path.stat().st_mode
        saved[path] = mode
        if WINDOWS and not path.is_file():
            continue
        path.chmod(mode & ~0o222)
    return saved


def restore_modes(saved):
    errors = []
    for path, mode in saved.items():
        try:
            path.chmod(mode)
        except OSError as exc:
            errors.append(exc)
    if errors:
        raise OSError(f"failed to restore {len(errors)} read-only entries") from errors[0]


def verify_queries(work, root, call):
    """Build disposable indexes with the existing producers. Only the archive runs queries."""
    knowledge = work / "knowledge"
    wiki = knowledge / "wiki"
    source = knowledge / "raw/current/scripts"
    snapshot = knowledge / "output/source"
    scripts = CLI_ROOT.parent / "scripts"
    page = "reference/components/tiny"
    title = "测试组件"
    for name, link, state in (("index", "reference/index", ""),
                              ("reference/index", "reference/components/index", ""),
                              ("reference/components/index", page, "active")):
        nav = wiki / (name + ".md")
        nav.parent.mkdir(parents=True, exist_ok=True)
        nav.write_text(f"---\ntitle: Guide\ncreated: 2026-01-01\nupdated: 2026-01-01\ntype: index\n"
                       f"tags: [overview]\n---\n# Guide\n| 入口 | 需求 | 状态 |\n|---|---|---|\n"
                       f"| [[{link}]] | {title} | {state} |\n", encoding="utf-8")
    article = wiki / (page + ".md")
    article.write_text(f"""---
title: tiny
created: 2026-01-01
updated: 2026-01-01
type: component
summary: 用于检验临时索引的独立条目
aliases: [{title}]
tags: [component]
dst_build: "fixture:qa"
sources: [components/tiny.lua]
reliability: verified
validation: source-reviewed
status: active
---
# tiny
## 快速判断
用于检验目录包的查询。
## 典型接入
调用 TestToggle。
## 验证记录
仅使用合成数据。
""", encoding="utf-8")
    lua = source / "components/tiny.lua"
    lua.parent.mkdir(parents=True)
    lua.write_text("local function TestToggle() end\nTestToggle()\n", encoding="utf-8")
    search = ("wiki", "search", title, "--knowledge-root", knowledge)
    roots = ("--source-root", source, "--snapshot-root", snapshot)
    query = ("source", "query", "definition", "TestToggle", *roots)
    read = call("wiki", "read", page + "#典型接入", "--knowledge-root", knowledge)
    assert read["native_report"]["results"][0]["path"] == article.relative_to(wiki).as_posix()
    for args in (search, query):
        call(*args, status=2, code="index_missing")
    assert not (knowledge / "output").exists()

    def prepare(script, *args):
        command = [sys.executable, "-B", "-X", "utf8", scripts / "tools" / script, *args]
        subprocess.run(command, cwd=work, check=True, stdout=subprocess.DEVNULL, timeout=60)

    prepare("wiki/update_index.py", "--wiki-root", wiki, "--format", scripts / "tests/fixtures/page-policy.md")
    prepare("source/parse_scripts.py", "--source-root", source, "--version-scheme", "fixture",
            "--version", "qa", "--snapshot-id", "qa", "--output", snapshot,
            "--binary", root / "backend" / binary_name("fullmoon-dst"), "components/tiny.lua")
    prepare("source/source_index.py", "build", *roots)
    original = inventory(knowledge / "output")
    match = call(*search)["native_report"]
    assert match["index_state"] == "current" and match["results"][0]["path"] == page + ".md"
    definition = call(*query)["native_report"]
    assert definition["status"] == "ok" and definition["returned"] == 1
    assert definition["results"][0]["name"] == "TestToggle"
    article.write_text(article.read_text(encoding="utf-8") + "\n改动\n", encoding="utf-8")
    lua.write_text("return 0\n", encoding="utf-8")
    for args, field in ((search, "index_state"), (query, "status")):
        stale = call(*args, status=2, code="index_stale")
        assert stale["native_exit"] == 1 and stale["native_report"][field] == "stale"
    assert inventory(knowledge / "output") == original


def verify(output, run):
    archive = output / (STEM + ARCHIVE_SUFFIX)
    assert (output / "SHA256SUMS").read_text().splitlines()[0] == f"{digest(archive)}  {archive.name}"
    run.mkdir()
    install = run / "只读 安装"
    work = run / "工作区, test"
    for path in (install, work, run / "home", run / "tmp"):
        path.mkdir()
    if WINDOWS:
        with ZipFile(archive) as z:
            for name in z.namelist():
                if not name.startswith(ARCHIVE_ROOT + "/"):
                    raise ValueError(f"unexpected archive member: {name}")
            z.extractall(install)
    else:
        subprocess.run(["tar", "-xzf", archive, "-C", install], check=True)
    root = install / ARCHIVE_ROOT
    cli = root / CLI_NAME
    check_native(root, (output, run))
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cli_version"] == __version__ and manifest["platform"] == PLATFORM
    assert inventory(root) == (manifest["files"], manifest["links"])
    runtime_notices.verify(root, manifest, WINDOWS)
    dest = root / "licenses"
    report = json.loads((dest / "components.json").read_bytes())
    package_notices.verify_inputs(dest, report["upstream_texts"], manifest, WINDOWS)
    package_notices.verify_copies(dest, WINDOWS)
    package_notices.verify_components(dest, report, WINDOWS)
    native = [name.replace("/", "-") for name in NATIVE_NOTICES]
    package_notices.check_texts(dest, native + ["TinyXML.txt"] + (["zlib-LICENSE"] if WINDOWS else []))
    if WINDOWS:
        python_source.check_file(root / "_internal/libffi-8.dll",
                                 python_source.locked(True)["files"]["DLLs/libffi-8.dll"])
        subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(root / "check-vc.ps1")],
                       check=True, timeout=30)
    for path in (cli, *(root / "backend" / binary_name(name) for name in TOOLS)):
        assert path.is_file() and (WINDOWS or os.access(path, os.X_OK))
    broken = run / "broken"
    shutil.copytree(root, broken, symlinks=True)
    saved = {}
    try:
        make_read_only(root, saved)
        before = inventory(install)
        env = isolated_env(run)
        checks = []

        def call(*args, status=0, code=None, program=cli, source=False):
            cmd = [str(program), "--json"]
            if source:
                cmd = [sys.executable, "-B", str(CLI_ROOT / "bin/dst-toolbox"), "--json",
                       "--backend-root", str(output.parent / "backend")]
            result = subprocess.run([*cmd, *(str(arg) for arg in args)], cwd=work,
                                    capture_output=True, timeout=45, env=env)
            assert not result.stderr and result.stdout.count(b"\n") == 1, (args, result.stderr[:180])
            report = json.loads(result.stdout)
            assert result.returncode == status and report["passed"] == (status == 0), (args, report)
            assert report["cli_version"] == __version__ and report["report_version"] == 1
            if code is not None:
                assert report["code"] == code, report
            if status:
                assert not report["artifacts"]
            checks.append([report["command"], status, report["code"]])
            return report["data"]

        call("--version")
        actions = call("capabilities")["actions"]
        assert {"assets.audit", "assets.anim.edit", "wiki.read", "source.query", "selftest"} <= set(actions)
        call("doctor", "--for", "assets.anim.pack", "--input-format", "scml")
        call("doctor", "--for", "assets.anim.unpack")
        call("--backend-root", work, "doctor", "--for", "assets.tex.pack", status=2, code="backend_unavailable")
        example = root / "examples"
        art = example / "scml/art"
        rgba = ("--compression", "rgba")
        call("assets", "tex", "pack", art / "body.png", "--out", "icon.tex", *rgba)
        call("assets", "tex", "unpack", "icon.tex", "--out", "icon.png")
        call("assets", "tex", "pack", art / "body.png", "--out", "source.tex", *rgba, source=True)
        original = digest(work / "icon.tex")
        assert digest(work / "source.tex") == original
        call("assets", "tex", "pack", art / "body.png", "--out", "icon.tex", status=2, code="output_exists")
        assert digest(work / "icon.tex") == original
        call("assets", "atlas", "pack", art, "--name", "icons", "--out", "atlas", *rgba)
        call("assets", "atlas", "inspect", "atlas/icons.xml")
        call("assets", "atlas", "unpack", "atlas/icons.xml", "--out", "slices")
        call("assets", "atlas", "pack", art, "--name", "icons", "--out", "reference", *rgba, source=True)
        for file in ("icons.xml", "icons.tex"):
            assert digest(work / "reference" / file) == digest(work / "atlas" / file)
        for image in ("body.png", "spark.png", "icon.png"):
            source = art / ("body.png" if image == "icon.png" else image)
            decoded = work / ("icon.png" if image == "icon.png" else "slices/" + image)
            with Image.open(source) as a, Image.open(decoded) as b:
                # The two fixtures use alpha 110. Quantizing premultiplied RGB costs one level.
                x, y = a.convert("RGBA"), b.convert("RGBA")
                assert x.size == y.size and x.getchannel("A").tobytes() == y.getchannel("A").tobytes()
                assert max(hi for _, hi in ImageChops.difference(x, y).getextrema()) <= 1
                for color in ("black", "white"):
                    bg = Image.new("RGBA", x.size, color)
                    assert Image.alpha_composite(bg, x).tobytes() == Image.alpha_composite(bg, y).tobytes()
        for name in ("swap_crystal", "crystal"):
            call("assets", "anim", "pack", example / "animation" / (name + ".json"), "--out", name + ".zip")
            call("assets", "validate", name + ".zip")
        assert "anim.bin" not in members(work / "swap_crystal.zip")
        call("assets", "build", "unpack", "crystal.zip", "--out", "skin")
        call("assets", "build", "pack", "skin/build.json", "--out", "plain.zip", "--strict", *rgba)
        edit = json.loads((work / "skin/build.json").read_bytes())
        png = work / "skin" / edit["symbols"][0]["frames"][0]["file"]
        with Image.open(png) as im:
            changed = im.convert("RGBA")
        color = (34, 55, 88, 255)
        assert changed.getpixel((1, 1)) != color
        changed.putpixel((1, 1), color)
        changed.save(png)
        call("assets", "build", "pack", "skin/build.json", "--out", "skin.zip", "--strict", *rgba)
        call("assets", "validate", "skin.zip")
        old, new = members(work / "crystal.zip"), members(work / "skin.zip")
        plain = members(work / "plain.zip")
        assert old["anim.bin"] == new["anim.bin"] == plain["anim.bin"]
        assert any(new[k] != plain.get(k) for k in new if k.endswith(".tex"))
        call("assets", "build", "unpack", "skin.zip", "--out", "after")
        after = json.loads((work / "after/build.json").read_bytes())
        with Image.open(work / "after" / after["symbols"][0]["frames"][0]["file"]) as decoded:
            assert decoded.convert("RGBA").getpixel((1, 1)) == color
        for name, frames in (("demo", 2), ("rig", 24)):
            args = ("assets", "anim", "pack", example / "scml" / (name + ".scml"), *rgba, "--out")
            call(*args, name + ".zip")
            call(*args, "source-" + name + ".zip", source=True)
            assert members(work / (name + ".zip")) == members(work / ("source-" + name + ".zip"))
            call("assets", "inspect", name + ".zip", "--details")
            data = call("assets", "anim", "unpack", name + ".zip", "--out", name, "--strict")
            assert data["status"] == "verified" and data["checked_frames"] == frames
            call("assets", "anim", "pack", name + "/" + data["project"], "--out", name + "-back.zip", *rgba)
            call("assets", "validate", name + "-back.zip")
        call("doctor", "--for", "assets.anim.render")
        preview = ("assets", "anim", "render", "demo.zip", "--bank", "demo_bank",
                   "--animation", "idle", "--facing", "down", "--frame", "1", "--out")
        frame = call(*preview, "frame.png")
        assert (frame["width"], frame["height"], frame["origin_px"]) == (52, 53, [19, 20])
        call(*preview, "source-frame.png", source=True)
        assert digest(work / "frame.png") == digest(work / "source-frame.png")
        track = preview[:-3]
        call(*track, "--out", "frames")
        assert digest(work / "frames/0001.png") == digest(work / "frame.png")
        assert call(*track, "--out", "clip.gif")["duration_ms"] == 50
        call(*track, "--sheet", "--out", "sheet.png")
        call(*track, "--frame", "0", "--override", "body=swap_crystal.zip:swap_crystal",
             "--show-bounds", "--show-layers", "--show-pivots", "--out", "debug.png")
        delta = call("assets", "anim", "diff", "plain.zip", "skin.zip", "--out", "delta")
        assert delta["anim_preserved"] and delta["changed_pixels"] > 0
        for kind in ("anim", "build"):
            call("assets", "binary", "export", "rig.zip", "--kind", kind, "--out", kind + ".json")
            call("assets", "binary", "import", kind + ".json", "--base", "rig.zip", "--out", kind + ".zip")
            assert members(work / (kind + ".zip")) == members(work / "rig.zip")
        call("assets", "build", "split", "crystal.zip", "--symbol", "body", "--out", "body.zip")
        call("assets", "build", "merge", "body.zip", "swap_crystal.zip", "--name", "joined",
             "--out", "joined.zip")
        call("assets", "build", "replace", "demo.zip", "--override", "body=swap_crystal.zip:swap_crystal",
             "--out", "equipped.zip")
        assert members(work / "equipped.zip")["anim.bin"] == members(work / "demo.zip")["anim.bin"]
        call("assets", "atlas", "preview", "atlas/icons.xml", "--out", "icons.png")
        call("assets", "batch", art, "--to", "tex", "--out", "textures", *rgba)
        call("assets", "batch", "textures", "--to", "png", "--out", "pictures")
        assert digest(work / "pictures/body.png") == digest(work / "icon.png")
        call("assets", "image", art / "body.png", "--preset", "inventory", "--out", "inventory.png")
        call("assets", "anim", "edit", "demo.zip", "--animation", "idle", "--fps", "20",
             "--translate", "3", "-1", "--out", "moved.zip")
        mod = work / "测试模组"
        mod.mkdir()
        shutil.copy(work / "demo.zip", mod / "demo.zip")
        (mod / "modmain.lua").write_text('Asset("ANIM", "demo.zip")', encoding="utf-8")
        assert call("assets", "catalog", mod, "--query", "idle")["total"] == 1
        assert call("assets", "audit", mod)["calls"] == 1
        (mod / "modmain.lua").write_text('Asset("ANIM", "absent.zip")', encoding="utf-8")
        assert call("assets", "audit", mod)["issues"][0]["code"] == "external_or_unknown"
        call("assets", "audit", mod, "--strict-local", status=1, code="asset_issues")
        verify_queries(work, root, call)
        assert {"dxt5", "lua"} <= set(call("selftest", "--out", "exchange")["checks"])
        if not WINDOWS:
            link = work / "自检链接"
            link.symlink_to(cli.resolve())
            assert "lua" in call("selftest", program=link)["checks"]
        assert call("selftest", "--compare", "exchange", source=True)["matched"]
        (work / "invalid.tex").write_bytes(b"KTEX")
        call("assets", "validate", "invalid.tex", status=1)
        for name in TOOLS:
            action = "assets.audit" if name == "fullmoon-dst" else "assets.anim.unpack"
            binary = broken / "backend" / binary_name(name)
            binary.write_bytes(b"changed")
            call("doctor", "--for", action, program=broken / cli.name, status=2, code="backend_integrity")
            call("--backend-root", binary.parent / ".." / "backend", "doctor", "--for", action,
                 program=broken / cli.name, status=2, code="backend_integrity")
            binary.unlink()
            call("doctor", "--for", action, program=broken / cli.name, status=2, code="backend_unavailable")
            shutil.copy(root / "backend" / binary_name(name), binary)
        (broken / "manifest.json").unlink()
        call("assets", "validate", "rig.zip", program=broken / cli.name)
        call("assets", "tex", "pack", art / "body.png", "--out", "never.tex",
             program=broken / cli.name, status=2, code="backend_integrity")
        assert not (work / "never.tex").exists()
        call("--backend-root", root / "backend", "doctor", "--for", "assets.anim.unpack", program=broken / cli.name)
        assert before == inventory(install)
        assert not list(work.rglob(".dst-*")), "staging directory was not cleaned up"
        assert not list((run / "tmp").iterdir()), "isolated temp directory is not empty"
    finally:
        restore_modes(saved)
    result = {"archive": digest(archive), "files": len(manifest["files"]), "links": len(manifest["links"]),
              "calls": len(checks), "checks": checks}
    (run / "verified.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{len(checks)} CLI checks passed; archive {result['archive']}")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run verification without -O")
    verify(*(Path(arg).resolve() for arg in sys.argv[1:]))
