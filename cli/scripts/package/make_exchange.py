"""Build the Windows side of the cross-platform exchange package from repository fixtures."""

import argparse
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

PACKAGE = Path(__file__).resolve().parents[2]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    cli = args.cli.resolve()
    output = args.output_root.resolve()
    exchange = output / "exchange-windows"
    archive = output / "dst-toolbox-exchange-windows-x64.zip"
    if output.exists() or archive.exists():
        raise SystemExit("output root and archive must not exist")
    output.mkdir(parents=True)
    exchange.mkdir()
    for name in ("textures", "atlas", "build", "animation", "scml", "reports"):
        (exchange / name).mkdir()
    examples = PACKAGE / "examples"
    shutil.copytree(examples / "scml", exchange / "scml", dirs_exist_ok=True)
    calls = []

    def call(label, *arguments):
        result = subprocess.run(
            [str(cli), "--json", *(str(value) for value in arguments)],
            cwd=exchange, capture_output=True, timeout=90,
        )
        assert not result.stderr and result.stdout.count(b"\n") == 1, (label, result.stderr[:200])
        report = json.loads(result.stdout.decode("utf-8"))
        assert result.returncode == 0 and report["passed"] is True, (label, report)
        (exchange / "reports" / (label + ".json")).write_bytes(result.stdout)
        calls.append({"label": label, "command": report["command"], "status": result.returncode,
                      "code": report["code"], "report": "reports/" + label + ".json"})
        return report

    # RGBA and DXT5 texture pairs, with an actual decode roundtrip.
    shutil.copyfile(examples / "animation/dim.png", exchange / "textures/rgba.png")
    call("tex-rgba-pack", "assets", "tex", "pack", "textures/rgba.png", "--out", "textures/rgba.tex",
         "--compression", "rgba")
    call("tex-rgba-unpack", "assets", "tex", "unpack", "textures/rgba.tex",
         "--out", "textures/rgba-decoded.png")
    shutil.copyfile(examples / "animation/lit.png", exchange / "textures/dxt5.png")
    call("tex-dxt5-pack", "assets", "tex", "pack", "textures/dxt5.png", "--out", "textures/dxt5.tex",
         "--compression", "dxt5")
    call("tex-dxt5-unpack", "assets", "tex", "unpack", "textures/dxt5.tex",
         "--out", "textures/dxt5-decoded.png")

    # XML + TEX atlas and its editable PNG folder.
    shutil.copytree(examples / "scml/art", exchange / "atlas/input")
    call("atlas-pack", "assets", "atlas", "pack", "atlas/input", "--name", "icons",
         "--out", "atlas/packed", "--compression", "rgba", "--uv-policy", "klei-half")
    call("atlas-inspect", "assets", "atlas", "inspect", "atlas/packed/icons.xml")
    call("atlas-unpack", "assets", "atlas", "unpack", "atlas/packed/icons.xml",
         "--out", "atlas/editable")

    # Pure Build (no anim.bin) and JSON-authored simple animation.
    call("build-pure", "assets", "anim", "pack", str(examples / "animation/swap_crystal.json"),
         "--out", "build/pure-build.zip", "--compression", "rgba")
    call("build-pure-validate", "assets", "validate", "build/pure-build.zip")
    call("animation-json", "assets", "anim", "pack", str(examples / "animation/crystal.json"),
         "--out", "build/simple-animation.zip", "--compression", "rgba")
    call("animation-json-validate", "assets", "validate", "build/simple-animation.zip")

    # SCML compile results and strict decompilation projects.
    for name in ("demo", "rig"):
        call("scml-" + name + "-pack", "assets", "anim", "pack", "scml/" + name + ".scml",
             "--out", "animation/" + name + ".zip", "--compression", "rgba")
        call("scml-" + name + "-validate", "assets", "validate", "animation/" + name + ".zip")
        call("scml-" + name + "-unpack", "assets", "anim", "unpack", "animation/" + name + ".zip",
             "--out", "animation/" + name + "-unpacked", "--strict")
    (exchange / "reports" / "calls.json").write_text(
        json.dumps({"version": 1, "calls": calls}, indent=2) + "\n", encoding="utf-8"
    )
    readme = [
        "# DST Toolbox Windows x64 exchange fixtures",
        "",
        "Generated from repository-authored synthetic examples on Windows x64. No game assets are included.",
        "The macOS comparison has not been performed yet; this archive only records the Windows side.",
        "",
        "- `textures/`: RGBA and DXT5 PNG/TEX pairs with decoded PNGs.",
        "- `atlas/`: XML + TEX atlas, editable PNG manifest, and unpacked tiles.",
        "- `build/`: pure Build ZIP and JSON-authored simple animation ZIP.",
        "- `animation/`: demo (2-frame) and rig (24-frame) SCML compile results plus strict decompiled projects.",
        "- `scml/`: original repository SCML inputs.",
        "- `reports/`: raw JSON reports for every CLI call.",
        "",
        "Verify with `Get-Content SHA256SUMS` and compare the same files on macOS using the recorded reports.",
        "",
    ]
    (exchange / "README.md").write_text("\n".join(readme), encoding="utf-8", newline="\n")
    lines = []
    for path in sorted(item for item in exchange.rglob("*") if item.is_file()):
        lines.append(f"{digest(path)}  {path.relative_to(exchange).as_posix()}")
    (exchange / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted([exchange, *exchange.rglob("*")], key=lambda p: p.relative_to(exchange).as_posix() if p != exchange else ""):
            relative = path.relative_to(exchange).as_posix() if path != exchange else ""
            name = "exchange-windows/" + (relative + "/" if path.is_dir() and relative else relative)
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (0o40755 if path.is_dir() else 0o100644) << 16
            data = b"" if path.is_dir() else path.read_bytes()
            info.compress_type = ZIP_STORED if path.is_dir() else ZIP_DEFLATED
            bundle.writestr(info, data, compress_type=info.compress_type,
                            compresslevel=None if path.is_dir() else 9)
    print(json.dumps({"exchange": str(exchange), "archive": str(archive), "archive_sha256": digest(archive),
                      "files": len(lines)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
