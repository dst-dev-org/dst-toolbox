"""Freeze the CLI and archive only the runtime, known tools, notices and fixtures."""

import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile

HERE = Path(__file__).resolve().parent
CLI_ROOT = HERE.parents[1]
SAMPLER = CLI_ROOT / "native/scml"
sys.path.insert(0, str(CLI_ROOT / "src"))
from dst_toolbox import __version__

TOOLS = ("ktech", "krane", "klei-scml-stage", "fullmoon-dst")
SCRIPTS = CLI_ROOT.parent / "scripts"
STEM = f"dst-toolbox-{__version__}-macos-arm64"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(root):
    files, links = {}, {}
    for path in sorted(root.rglob("*")):
        key = path.relative_to(root).as_posix()
        if path.is_symlink():
            link = path.readlink()
            if link.is_absolute() or not path.resolve(strict=True).is_relative_to(root.resolve()):
                raise ValueError(f"unexpected symlink: {key}")
            links[key] = str(link)
        elif path.is_file() and key != "manifest.json":
            files[key] = digest(path)
    return files, links


def check_native(root):
    """Validate the final, signed Mach-O files, including indirect Pillow libraries."""
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if os.fsencode(Path.home()) + b"/" in path.read_bytes():
            raise ValueError(f"embedded home path: {path.name}")
        if path.name not in (*TOOLS, "dst-toolbox") and path.suffix not in (".dylib", ".so"):
            continue
        if subprocess.check_output(["lipo", "-archs", path], text=True).strip() != "arm64":
            raise ValueError(f"unexpected architecture: {path.name}")
        subprocess.run(["codesign", "--verify", "--strict", path], check=True)
        for line in subprocess.check_output(["otool", "-L", path], text=True).splitlines()[1:]:
            dep = line.strip().split(" (compatibility")[0]
            if dep.startswith(("/usr/lib/", "/System/Library/")):
                continue
            if dep.startswith("@rpath/") and (root / "_internal" / dep[7:]).is_file():
                continue
            raise ValueError(f"unexpected dependency: {path.name} -> {dep}")


def notices(run, dest):
    dest.mkdir()
    src = run / "src"
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(CLI_ROOT.parent / name, dest / f"dst-toolbox-{name}.txt")
    for name in ("ImageMagick/LICENSE", "ImageMagick/NOTICE", "libpng/LICENSE",
                 "ktools/LICENSE.txt", "ktools/NOTICE.txt", "ktools/lib/boost/LICENSE_1_0.txt",
                 "ktools/lib/squish/LICENSE.txt", "ktools/lib/tclap/LICENSE.txt",
                 "ktools/lib/pugixml/LICENSE.md"):
        shutil.copyfile(src / name, dest / name.replace("/", "-"))
    shutil.copyfile(run / "sampler/upstream/LICENSE", dest / "Klei.txt")
    tiny = (run / "sampler/upstream/src/app/scml/tinyxml.h").read_bytes()
    (dest / "TinyXML.txt").write_bytes(tiny[:tiny.index(b"*/") + 2])
    shutil.copyfile(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", dest / "Python.txt")
    shutil.copyfile(SCRIPTS / "fullmoon-dst/Cargo.lock", dest / "fullmoon-dst-Cargo.lock")
    for package in ("pyinstaller", "pillow", "defusedxml", "pyyaml"):
        dist = metadata.distribution(package)
        license_file, = [p for p in dist.files if p.name in ("LICENSE", "COPYING.txt")]
        shutil.copyfile(dist.locate_file(license_file), dest / f"{package}.txt")


def freeze(run, output):
    if (sys.platform, platform.machine()) != ("darwin", "arm64"):
        raise SystemExit("macOS arm64 required")
    output.mkdir()
    work = run / (output.name + "-work")
    work.mkdir()
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onedir", "--target-arch", "arm64",
        "--paths", CLI_ROOT / "src", "--additional-hooks-dir", HERE / "hooks",
        "--paths", SCRIPTS / "tools", "--paths", SCRIPTS / "tools/source",
        "--paths", SCRIPTS / "tools/wiki", "--paths", SCRIPTS / "tools/verify",
        "--specpath", work, "--workpath", work, "--distpath", work / "dist",
        "--name", "dst-toolbox", CLI_ROOT / "bin/dst-toolbox",
    ], cwd=CLI_ROOT, check=True)
    root = work / "dist/dst-toolbox"
    (root / "backend").mkdir()
    for tool in TOOLS:
        target = root / "backend" / tool
        shutil.copy(run / "backend" / tool, target)
        # Strip local object paths from debug records on the staged copy only.
        subprocess.run(["strip", "-S", target], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", target], check=True)
    notices(run, root / "licenses")
    shutil.copyfile(HERE / "PREVIEW.md", root / "README.md")
    for name in ("scml/demo.scml", "scml/rig.scml", "scml/art/body.png", "scml/art/spark.png",
                 "animation/crystal.json", "animation/swap_crystal.json", "animation/dim.png",
                 "animation/lit.png", "animation/held.png"):
        target = root / "examples" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CLI_ROOT / "examples" / name, target)
    check_native(root)
    files, links = inventory(root)
    manifest = {
        "cli_version": __version__, "platform": "macos-arm64", "channel": "local-preview",
        "python": platform.python_version(),
        "packages": {d.name: d.version for d in metadata.distributions()},
        "native_sources": {f.name: digest(f) for f in sorted(run.glob("*.tar.gz"))},
        "sampler": json.loads((SAMPLER / "upstream.lock.json").read_text())["commit"],
        "files": files, "links": links,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return root


def archive(root, output):
    path = output / (STEM + ".tar.gz")
    with tarfile.open(path, "x:gz", format=tarfile.GNU_FORMAT) as tar:
        for file in [root, *sorted(root.rglob("*"))]:
            info = tar.gettarinfo(str(file), str(Path(STEM) / file.relative_to(root)))
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if info.isfile():
                with file.open("rb") as stream:
                    tar.addfile(info, stream)
            else:
                tar.addfile(info)
    (output / "SHA256SUMS").write_text(f"{digest(path)}  {path.name}\n")
    print(path)


if __name__ == "__main__":
    build, destination = map(Path, sys.argv[1:])
    archive(freeze(build, destination), destination)
