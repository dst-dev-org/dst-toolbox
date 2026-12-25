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

import python_source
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
    "CPython-incorporated.txt": (
        runtime_notices.RAW + "python/cpython/v3.13.18/Doc/license.rst#licenses-and-acknowledgements-for-incorporated-software",
        "57d3b6ff37629ee267ce0068f0c6aaf173bba0bdc3146b9a30bc86ea2b676f6c",
    ),
    "SCMLpp-MIT.txt": (
        runtime_notices.RAW + "qaze/scml-pp/57d49584d7d4b3687ef27154fe6d9df1321ee721/LICENSE.txt",
        "1b5e9b30f1915acff39a2c743cfa92752c230d01d667805f4811b72d841069da",
    ),
    "COPYRIGHT-library.html": (
        "https://static.rust-lang.org/dist/channel-rust-1.99.0.toml",
        "5647be074c8edf7339fd863055923a8fc80bc5610a8d4661ec3b767b9d392c27",
    ),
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
    "MinGW-runtime.txt": (
        MINGW + "COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt",
        "1db8da07b436c68833c0673ffee3d9fcb2526047f3820b81661865dfedc79a1f",
    ),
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


def input_files(windows):
    scml = CLI / "native/scml"
    ktech = CLI / "scripts/ktech"
    wheels = "requirements-windows.txt" if windows else "requirements-macos.txt"
    inputs = [
        scml / "upstream.lock.json", scml / "upstream.sha256", scml / "filtered.sha256", *scml.glob("*.patch"),
        *ktech.glob("*.patch"), HERE / wheels, python_source.LOCK,
        CRATE / "Cargo.toml", CRATE / "rust-toolchain.toml",
    ]
    if windows:
        inputs.extend((ktech / "windows-sources.lock.json", ktech / "imagemagick-windows.py"))
    yield "fullmoon-dst-Cargo.lock", CRATE / "Cargo.lock"
    for path in inputs:
        yield f"inputs/{path.parent.name}/{path.name}", path


def build_inputs(dest, windows):
    for name, path in input_files(windows):
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def verify_copies(dest, windows):
    for name, path in input_files(windows):
        if (dest / name).read_bytes() != path.read_bytes():
            raise ValueError(f"changed build input: {name}")
    license_key = "LICENSE.txt" if windows else "lib/python3.13/LICENSE.txt"
    digest = hashlib.sha256((dest / "Python.txt").read_bytes()).hexdigest()
    if digest != python_source.locked(windows)["files"][license_key]:
        raise ValueError("CPython license mismatch")


def source_metadata(windows):
    """These lock files are independent of the generated archive manifest."""
    native = json.loads((CLI / "scripts/ktech/windows-sources.lock.json").read_bytes())["sources"]
    sampler = json.loads((CLI / "native/scml/upstream.lock.json").read_bytes())
    python = python_source.locked(windows)
    return {
        "native_sources": {name + ".tar.gz": item["sha256"] for name, item in native.items()
                           if windows or name != "zlib"},
        "sampler": sampler["commit"], "python": python["version"], "python_source": python,
    }


def verify_inputs(dest, report, manifest, windows):
    for name, value in source_metadata(windows).items():
        if manifest.get(name) != value:
            raise ValueError(f"incorrect package source: {name}")
    expected = COMMON_TEXTS | (WINDOWS_TEXTS if windows else {})
    if set(report) != set(expected):
        raise ValueError("unexpected upstream notice set")
    for name, (url, checksum) in expected.items():
        if (report[name] != {"url": url, "sha256": checksum}
                or hashlib.sha256((dest / name).read_bytes()).hexdigest() != checksum):
            raise ValueError(f"upstream notice mismatch: {name}")


def check_texts(dest, names):
    if not isinstance(names, list) or not names:
        raise ValueError("missing component notice")
    for name in names:
        path = dest / name
        if (not path.resolve().is_relative_to(dest.resolve()) or path.is_symlink()
                or not path.is_file() or not path.stat().st_size):
            raise ValueError(f"missing or redirected notice: {name}")


def verify_components(dest, report, windows):
    target = "x86_64-pc-windows-gnu" if windows else "aarch64-apple-darwin"
    rust = report["rust"]
    if rust.get("target") != target or not rust.get("crates"):
        raise ValueError("missing Rust inventory")
    packages = tomllib.loads((CRATE / "Cargo.lock").read_text(encoding="utf-8"))["package"]
    lock = {(p["name"], p["version"]): p["checksum"] for p in packages if p.get("source") == REGISTRY}
    seen = set()
    for row in rust["crates"]:
        key = row["name"], row["version"]
        if key in seen or key not in lock or row["sha256"] != lock[key]:
            raise ValueError("Rust crate differs from lock")
        seen.add(key)
        check_texts(dest, row["texts"])
    if not {"full_moon", "full_moon_derive"} <= {key[0] for key in seen}:
        raise ValueError("missing Full Moon sources")
    for name in RUNTIME_WHEELS:
        check_texts(dest, report["wheels"][name])
    for name in ("LICENSE", "NOTICE"):
        if (dest / f"dst-toolbox-{name}.txt").read_bytes() != (CLI.parent / name).read_bytes():
            raise ValueError(f"changed project {name}")
    if (dest / "Klei.txt").read_bytes() != (CLI / "licenses/Klei.txt").read_bytes():
        raise ValueError("unexpected Klei notice")


def collect(dest, windows, *, channel="local-preview"):
    build_inputs(dest, windows)
    report = {
        "upstream_texts": upstream_notices(dest, windows),
        "rust": rust_notices(dest, windows),
        "wheels": {
            package: wheel_notices(package, dest)
            for package in RUNTIME_WHEELS
        },
    }
    report["runtime"] = runtime_notices.collect(dest.parent, windows, channel=channel)
    (dest / "components.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                                          encoding="utf-8")
