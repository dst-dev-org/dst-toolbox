"""Collect build provenance and component notices without exposing local paths."""

import hashlib
from importlib import metadata
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import tomllib

import runtime_notices

HERE = Path(__file__).resolve().parent
CLI = HERE.parents[1]
CRATE = CLI.parent / "scripts/fullmoon-dst"
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
RUNTIME_WHEELS = runtime_notices.RUNTIME_WHEELS
NOTICE_NAMES = ("LICENSE", "LICENCE", "COPYING", "UNLICENSE", "NOTICE", "COPYRIGHT")


GCC = "https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-15.2.0/"
MINGW = "https://raw.githubusercontent.com/mingw-w64/mingw-w64/v14.0.0/"
COMMON_TEXTS = {
    "MPL-2.0.txt": (
        "https://www.mozilla.org/media/MPL/2.0/index.815ca599c9df.txt",
        "fab3dd6bdab226f1c08630b1dd917e11fcb4ec5e1e020e2c16f83a0a13863e85",
    ),
    "GPL-3.0.txt": (
        GCC + "COPYING3",
        "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903",
    ),
}
WINDOWS_TEXTS = {
    "GCC-Runtime-3.1.txt": (
        GCC + "COPYING.RUNTIME",
        "9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74",
    ),
    "MinGW-w64.txt": (
        MINGW + "COPYING",
        "99a69660981156c21336fdb5661f89341b013c94e4bf9e1c7467b4745718397f",
    ),
    "winpthreads.txt": (
        MINGW + "mingw-w64-libraries/winpthreads/COPYING",
        "63263614cdd29f2f93cba85e992f041b31f9fc7b4033692f31269489a8a1b177",
    ),
}


def upstream_notices(dest, windows):
    sources = {}
    for name, (url, checksum) in (COMMON_TEXTS | (WINDOWS_TEXTS if windows else {})).items():
        raw = (CLI / "licenses" / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != checksum:
            raise ValueError(f"license checksum mismatch: {name}")
        (dest / name).write_bytes(raw)
        sources[name] = {"url": url, "sha256": checksum}
    return sources


def wheel_notices(package, dest):
    """Keep all wheel notice files, including nested attribution and older layouts."""
    dist = metadata.distribution(package)
    texts = []
    for entry in sorted(dist.files or (), key=str):
        path = PurePosixPath(str(entry).replace("\\", "/"))
        if not (path.parts[0].endswith(".dist-info") and ".." not in path.parts):
            continue
        if path.parts[1:2] != ("licenses",) and not path.name.upper().startswith(NOTICE_NAMES):
            continue
        target = Path("wheels", package, *path.parts[1:])
        (dest / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(dist.locate_file(entry), dest / target)
        texts.append(target.as_posix())
    if not texts:
        raise ValueError(f"missing wheel notices: {package}")
    return texts


def crate_texts(stem, checksum, cache, dest):
    # Verify the actual .crate, then read regular root-level notices directly.
    # Cargo's unpacked source directory may contain local edits.
    for archive in sorted(cache.glob(f"*/{stem}.crate")):
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == checksum:
                break
    else:
        raise ValueError(f"locked crate missing or checksum mismatch: {stem}")
    texts = []
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            path = PurePosixPath(member.name)
            if not (member.isfile() and path.parent == PurePosixPath(stem)
                    and path.name.upper().startswith(NOTICE_NAMES)):
                continue
            target = Path("rust", stem, path.name)
            (dest / target).parent.mkdir(parents=True, exist_ok=True)
            with (dest / target).open("xb") as output:
                shutil.copyfileobj(source.extractfile(member), output)
            texts.append(target.as_posix())
    return sorted(texts)


def crate_records(tree, lock, cache, dest):
    records = {}
    for line in tree.splitlines():
        package, license_id = line.rsplit("|", 1)
        name, version = package.split()[:2]
        key = name, version.removeprefix("v")
        if name == "fullmoon-dst" or key in records:
            continue
        if key not in lock:
            raise ValueError(f"crate missing from crates.io lock: {key}")
        stem = "-".join(key)
        texts = crate_texts(stem, lock[key], cache, dest)
        if not texts and license_id == "MPL-2.0" and (dest / "MPL-2.0.txt").is_file():
            texts = ["MPL-2.0.txt"]
        if not texts:
            raise ValueError(f"missing crate license: {stem}")
        records[key] = {
            "name": name, "version": key[1], "license": license_id, "texts": texts,
            "sha256": lock[key], "source": f"https://static.crates.io/crates/{name}/{stem}.crate",
        }
    if not records:
        raise ValueError("empty Rust dependency tree")
    return [records[key] for key in sorted(records)]


def rust_notices(dest, windows):
    target = "x86_64-pc-windows-gnu" if windows else "aarch64-apple-darwin"
    command = ["cargo"]
    if windows:
        channel = tomllib.loads((CRATE / "rust-toolchain.toml").read_text(encoding="utf-8"))["toolchain"]["channel"]
        command.append(f"+{channel}-{target}")
    # metadata includes unused optional dependencies. Match Cargo's target graph
    # including proc macros and build scripts but excluding tests and examples.
    tree = subprocess.check_output(
        [*command, "tree", "--locked", "--offline", "--target", target, "--edges", "normal,build",
         "--prefix", "none", "--no-dedupe", "--format", "{p}|{l}"],
        cwd=CRATE, encoding="utf-8",
    )
    packages = tomllib.loads((CRATE / "Cargo.lock").read_text(encoding="utf-8"))["package"]
    lock = {(p["name"], p["version"]): p["checksum"] for p in packages if p.get("source") == REGISTRY}
    home = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo")
    records = crate_records(tree, lock, home / "registry/cache", dest)
    return {"target": target, "crates": records}


def build_inputs(dest, windows):
    scml = CLI / "native/scml"
    ktech = CLI / "scripts/ktech"
    wheels = "requirements-windows.txt" if windows else "requirements-macos.txt"
    inputs = [
        scml / "upstream.lock.json", scml / "upstream.sha256", *scml.glob("*.patch"),
        *ktech.glob("*.patch"), HERE / wheels,
        CRATE / "Cargo.toml", CRATE / "rust-toolchain.toml",
    ]
    if windows:
        inputs.extend((ktech / "windows-sources.lock.json", ktech / "imagemagick-windows.py"))
    for path in inputs:
        folder = dest / "inputs" / path.parent.name
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, folder / path.name)
    shutil.copyfile(CRATE / "Cargo.lock", dest / "fullmoon-dst-Cargo.lock")


def collect(dest, windows):
    build_inputs(dest, windows)
    report = {
        "upstream_texts": upstream_notices(dest, windows),
        "rust": rust_notices(dest, windows),
        "wheels": {
            package: wheel_notices(package, dest)
            for package in RUNTIME_WHEELS
        },
    }
    report["runtime"] = runtime_notices.collect(dest.parent, windows)
    (dest / "components.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                                          encoding="utf-8")
