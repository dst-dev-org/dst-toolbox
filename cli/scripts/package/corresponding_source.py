"""Prepare or verify the source companion from a clean checkout and pinned inputs."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from runtime_notices import WINDOWS_LIBFFI, WINDOWS_REFERENCES

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SCML = REPO / "cli/native/scml"
COMPANION = HERE / "corresponding"
REGULAR = 0o100644
EXECUTABLE = 0o100755


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked(path, expected):
    data = path.read_bytes()
    if sha(data) != expected:
        raise ValueError(f"source checksum mismatch: {path.name}")
    return data


def check_path(name):
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or str(path) != name or "\\" in name or ":" in name
            or any(part.lower() in {".git", ".."} for part in path.parts)):
        raise ValueError(f"unexpected source path: {name}")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO)


def project():
    """Git attributes must not silently omit or substitute committed source."""
    if git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("source packaging requires a clean checkout")
    rev, tree = git("rev-parse", "HEAD", "HEAD^{tree}").decode().split()
    entries = {}
    for row in git("ls-tree", "-rz", tree).decode().split("\0")[:-1]:
        meta, name = row.split("\t", 1)
        mode, kind, blob = meta.split()
        check_path(name)
        if kind != "blob" or int(mode, 8) not in (REGULAR, EXECUTABLE):
            raise ValueError(f"unexpected Git entry: {name}")
        entries[name] = int(mode, 8), blob
    files = {}
    with ZipFile(BytesIO(git("-c", "core.autocrlf=false", "archive", "--format=zip", rev))) as z:
        if z.comment.decode() != rev:
            raise ValueError("wrong archive revision")
        for info in z.infolist():
            if info.is_dir():
                continue
            name, data = info.filename, z.read(info)
            mode = info.external_attr >> 16 or REGULAR
            blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            if entries.pop(name, None) != (mode, blob):
                raise ValueError(f"archive differs from Git tree: {name}")
            files["project/" + name] = mode, data
    if entries:
        raise ValueError("archive omitted committed files")
    return {"revision": rev, "tree": tree}, files


# Only applied to archives named and pinned in the companion lock. Retain
# configure inputs, build recipes, license texts and source (including bootloader).
OMIT = ("test/src/", "Tests/", "tests/functional/", "tests/unit/", "tests/legacy_tests/",
        "Lib/test/", "Mac/Resources/iconsrc/", "Modules/_xxtestfuzz/fuzz_",
        "Lib/idlelib/idle_test/", "Lib/ensurepip/_bundled/", "Doc/", "docs/",
        "PyInstaller/bootloader/", "PerlMagick/t/", "PerlMagick/demo/", "images/",
        "tests/files/", "contrib/pngsuite/", "icons/", "news/")
NON_SOURCE = frozenset("""
    .p12 .pem .key .cert .crt .der .cer .lzma .gmo .ref .ods .odg .info
    .exe .msi .dll .pyd .so .dylib .a .lib .o .obj .bin .tex .whl .egg .pyc .mo
    .png .jpg .jpeg .gif .tif .tiff .miff .svg .ico .icns .bmp .webp .ttf .otf
    .icm .icc .pdf .chm .cat .nib .pk .raw .psd .ppm .pbm .pgm .xbm .ras .wav .mp3 .zip .tar .xz .gz .bz2
""".split())


def include(name):
    return not name.startswith(OMIT) and PurePosixPath(name).suffix.lower() not in NON_SOURCE


def source_tar(data):
    """Normalize tar headers, removing local paths, links and unused payloads."""
    out = BytesIO()
    seen = set()
    with tarfile.open(fileobj=BytesIO(data)) as src, tarfile.open(
        fileobj=out, mode="w", format=tarfile.GNU_FORMAT
    ) as dest:
        for member in src:
            if not member.isfile():
                continue
            check_path(member.name)
            _, name = member.name.split("/", 1)
            if member.name.startswith("openssl-") and name.startswith(("test/", "demos/", "fuzz/")):
                continue
            if not include(name):
                continue
            if member.name in seen:
                raise ValueError(f"duplicate source member: {name}")
            seen.add(member.name)
            info = tarfile.TarInfo(member.name)
            info.size = member.size
            info.mode = 0o755 if member.mode & 0o111 else 0o644
            info.mtime = 946684800
            dest.addfile(info, src.extractfile(member))
    return out.getvalue()


def add(archive, name, data, mode=REGULAR):
    check_path(name)
    info = ZipInfo(name)
    info.create_system = 3
    info.external_attr = mode << 16
    archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=6)


def verify_members(archive, expected):
    if len(archive.infolist()) != len(expected) or set(archive.namelist()) != set(expected):
        raise ValueError("unexpected or missing source files")
    for info in archive.infolist():
        if (info.external_attr >> 16, sha(archive.read(info))) != expected[info.filename]:
            raise ValueError(f"unexpected content or mode: {info.filename}")


def dependencies():
    """Check final bytes against the tracked locks, independent of the ZIP."""
    lock = json.loads((COMPANION / "sources.lock.json").read_bytes())
    originals = json.loads((HERE.parent / "ktech/windows-sources.lock.json").read_bytes())["sources"]
    for interpreter in json.loads((HERE / "python-sources.lock.json").read_bytes()).values():
        if f"python/Python-{interpreter['version']}.tar" not in lock:
            raise ValueError("missing matching CPython source")
        stamp = interpreter["url"].split("/download/")[1].split("/")[0]
        if not any(name.endswith(f"-{stamp}.tar") for name in lock):
            raise ValueError("missing matching interpreter build recipe")
    for platform in ("windows", "macos"):
        for requirement in (HERE / f"requirements-{platform}.txt").read_text().splitlines():
            if requirement.startswith(("pyinstaller==", "pyinstaller-hooks-contrib==", "pyyaml==",
                                       "pillow==", "defusedxml==")):
                key = requirement.split()[0].replace("-", "_").replace("==", "-")
                if f"sdist/{key}.tar" not in lock:
                    raise ValueError(f"missing matching Python package source: {key}")
    for key, row in originals.items():
        if lock[f"native/{key}.tar"]["sha256"] != row["sha256"]:
            raise ValueError(f"stale native source lock: {key}")
    hashes = {name: row["tar_sha256"] for name, row in lock.items()}
    for f in ("upstream.sha256", "filtered.sha256"):
        for line in (SCML / f).read_text().splitlines():
            checksum, name = line.split("  ")
            hashes["scml/" + name] = checksum
    cargo = tomllib.loads((REPO / "scripts/fullmoon-dst/Cargo.lock").read_text())
    for crate in cargo["package"]:
        if "checksum" in crate:
            hashes[f"cargo/{crate['name']}-{crate['version']}.crate"] = crate["checksum"]
    return lock, hashes


def companion():
    identity, files = project()
    files["README.md"] = files["project/cli/scripts/package/corresponding/README.md"]
    lock, hashes = dependencies()
    identity["sha256"] = {name: sha(data) for name, (_, data) in files.items()} | hashes
    files["sources.json"] = REGULAR, (json.dumps(identity, indent=2, sort_keys=True) + "\n").encode()
    return files, lock, hashes


def create(args):
    files, lock, hashes = companion()
    roots = {"inputs": args.inputs, "supplement": args.supplement}
    if args.output.resolve().is_relative_to(REPO):
        raise ValueError("output must be outside the checkout")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        temp = Path(tmp)
        subprocess.run([sys.executable, "-B", SCML / "fetch.py", temp / "upstream",
                        "--from-upstream", args.inputs / "scml/upstream"], check=True)
        candidate = temp / "candidate.zip"
        with ZipFile(candidate, "x") as archive:
            for name, (mode, data) in files.items():
                add(archive, name, data, mode)
            for name, expected in sorted(hashes.items()):
                if name in lock:
                    entry = lock[name]
                    path = (args.ktools if name == "native/ktools.tar"
                            else roots[entry["cache"]] / entry["path"])
                    data = source_tar(checked(path, entry["sha256"]))
                    if sha(data) != expected:
                        raise ValueError(f"filtered tar mismatch: {name}")
                else:
                    path = temp / name.removeprefix("scml/") if name.startswith("scml/") else args.inputs / name
                    data = checked(path, expected)
                add(archive, name, data)
        verify(candidate)
        with candidate.open("rb") as src, args.output.open("xb") as out:
            shutil.copyfileobj(src, out)


def check_libffi(recipe, notice):
    """Bind the source archive to the Windows build step after git clone."""
    build = ("\n" + recipe).partition("\ndef build_libffi(")[2].partition("\ndef ")[0]
    pins = re.findall(r'"checkout",\s*"([0-9a-f]{40})"', build)
    if pins != [WINDOWS_LIBFFI]:
        raise ValueError("Windows libffi checkout differs from the pinned recipe")
    if sha(notice) != WINDOWS_REFERENCES["libffi"][1]:
        raise ValueError("Windows libffi license differs from the runtime notice")


def verify(path):
    files, _, hashes = companion()
    expected = {name: (mode, sha(data)) for name, (mode, data) in files.items()}
    expected.update({name: (REGULAR, digest) for name, digest in hashes.items()})
    with ZipFile(path) as archive:
        verify_members(archive, expected)
        with tarfile.open(fileobj=BytesIO(archive.read("python/pbs-20260728.tar"))) as pbs:
            recipe = pbs.extractfile("python-build-standalone-20260728/cpython-windows/build.py").read()
        source = f"python/cpython-source-deps-libffi-{WINDOWS_LIBFFI}.tar"
        with tarfile.open(fileobj=BytesIO(archive.read(source))) as ffi:
            notice = ffi.extractfile(f"cpython-source-deps-{WINDOWS_LIBFFI}/LICENSE").read()
        check_libffi(recipe.decode("utf-8"), notice)
        if notice != archive.read("project/cli/licenses/runtime-libffi-windows.txt"):
            raise ValueError("Windows libffi notice differs from source")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    pack = actions.add_parser("create")
    for name in ("inputs", "supplement", "ktools", "output"):
        pack.add_argument("--" + name, type=Path, required=True)
    actions.add_parser("verify").add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "create":
        create(args)
    else:
        verify(args.output)
    with args.output.open("rb") as archive:
        print(hashlib.file_digest(archive, "sha256").hexdigest(), args.output.name)


if __name__ == "__main__":
    main()
