"""Freeze the CLI and archive only the runtime, known tools, notices and fixtures."""

import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import package_notices
import python_source
import runtime_notices

HERE = Path(__file__).resolve().parent
CLI_ROOT = HERE.parents[1]
SAMPLER = CLI_ROOT / "native/scml"
sys.path.insert(0, str(CLI_ROOT / "src"))
from dst_toolbox import __version__
from dst_toolbox.assets.files import is_link

TOOLS = ("ktech", "krane", "klei-scml-stage", "fullmoon-dst")
NATIVE_NOTICES = (
    "ImageMagick/LICENSE", "ImageMagick/NOTICE", "libpng/LICENSE",
    "ktools/LICENSE.txt", "ktools/NOTICE.txt", "ktools/lib/boost/LICENSE_1_0.txt",
    "ktools/lib/squish/LICENSE.txt", "ktools/lib/tclap/LICENSE.txt",
    "ktools/lib/pugixml/LICENSE.md",
)
SCRIPTS = CLI_ROOT.parent / "scripts"
WINDOWS = sys.platform == "win32"
PLATFORM = "windows-x64" if WINDOWS else "macos-arm64"
STEM = f"dst-toolbox-{__version__}-{PLATFORM}"
ARCHIVE_ROOT = "dst-toolbox" if WINDOWS else STEM
ARCHIVE_SUFFIX = ".zip" if WINDOWS else ".tar.gz"
CLI_NAME = "dst-toolbox.exe" if WINDOWS else "dst-toolbox"


def binary_name(tool):
    return tool + ".exe" if WINDOWS else tool


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(root):
    files, links = {}, {}

    def walk(directory):
        for path in sorted(directory.iterdir(), key=lambda item: item.name):
            key = path.relative_to(root).as_posix()
            if is_link(path):
                if WINDOWS:
                    raise ValueError(f"unexpected link: {key}")
                link = path.readlink()
                if link.is_absolute() or not path.resolve(strict=True).is_relative_to(root.resolve()):
                    raise ValueError(f"unexpected symlink: {key}")
                links[key] = str(link)
            elif path.is_dir():
                walk(path)
            elif path.is_file() and key != "manifest.json":
                files[key] = digest(path)

    walk(root)
    return (
        {key: files[key] for key in sorted(files)},
        {key: links[key] for key in sorted(links)},
    )


def _local_path_patterns(extra_paths=()):
    roots = [Path.home(), CLI_ROOT, CLI_ROOT.parent, CLI_ROOT.parent.parent]
    roots.extend(Path(path) for path in extra_paths if path is not None)
    patterns = set()
    for root in roots:
        try:
            text = str(root.resolve(strict=False))
        except OSError:
            continue
        if len(text) < 4:
            continue
        for variant in {text, text.replace("\\", "/"), text.lower()}:
            for encoding in ("utf-8", "utf-16-le"):
                raw = variant.encode(encoding)
                patterns.add((raw, raw.lower()))
    return patterns


def check_embedded_paths(root, extra_paths=()):
    patterns = _local_path_patterns(extra_paths)
    for path in root.rglob("*"):
        if is_link(path) or not path.is_file():
            continue
        data = path.read_bytes()
        lowered = data.lower()
        for raw, lower in patterns:
            if raw in data or lower in lowered:
                raise ValueError(f"embedded local path: {path.relative_to(root).as_posix()}")


_SYSTEM_DLLS = frozenset({
    "advapi32.dll", "bcrypt.dll", "bcryptprimitives.dll", "cabinet.dll", "cfgmgr32.dll", "comctl32.dll",
    "comdlg32.dll", "credui.dll", "crypt32.dll", "d3d11.dll", "dbghelp.dll", "dnsapi.dll",
    "dwmapi.dll", "dxgi.dll", "gdi32.dll", "gdiplus.dll", "imm32.dll", "iphlpapi.dll",
    "kernel32.dll", "kernelbase.dll", "mpr.dll", "mscoree.dll", "msimg32.dll",
    "msvcrt.dll", "mswsock.dll", "ncrypt.dll", "netapi32.dll", "ntdll.dll", "ole32.dll",
    "oleaut32.dll", "opengl32.dll", "propsys.dll", "psapi.dll", "rpcrt4.dll", "secur32.dll", "sechost.dll",
    "setupapi.dll", "shell32.dll", "shlwapi.dll", "ucrtbase.dll", "urlmon.dll", "user32.dll",
    "userenv.dll", "usp10.dll", "uxtheme.dll", "version.dll", "winhttp.dll", "wininet.dll",
    "winmm.dll", "winspool.drv", "wintrust.dll", "ws2_32.dll", "wtsapi32.dll",
})


def _is_system_dll(name):
    lowered = name.lower()
    return (
        lowered in _SYSTEM_DLLS
        or re.fullmatch(r"(?:api|ext)-ms-win-[a-z0-9-]+\.dll", lowered) is not None
    )


def check_pe(path, available=frozenset()):
    """Both normal and delayed imports must resolve to allowed x64 dependencies."""
    try:
        import pefile
    except ImportError:
        raise ValueError("pefile is required to inspect Windows backends") from None
    try:
        pe = pefile.PE(str(path), fast_load=True)
    except pefile.PEFormatError:
        raise ValueError(f"not a PE file: {path.name}") from None
    try:
        if pe.FILE_HEADER.Machine != 0x8664 or pe.OPTIONAL_HEADER.Magic != 0x20B:
            raise ValueError(f"expected x64 PE: {path.name}")
        directories = [
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
        ]
        pe.parse_data_directories(directories=directories)
        imports = [(entry.dll, False) for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", ())]
        imports.extend((entry.dll, True) for entry in getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", ()))
        for raw, delayed in imports:
            if isinstance(raw, bytes):
                try:
                    dll = raw.decode("ascii")
                except UnicodeDecodeError:
                    raise ValueError(f"unreadable import in: {path.name}") from None
            else:
                dll = str(raw)
            # Optional ext-* contracts may not resolve at process startup.
            optional_static = not delayed and dll.lower().startswith("ext-ms-win-")
            if optional_static or (not _is_system_dll(dll) and dll.lower() not in available):
                raise ValueError(f"unexpected import in {path.name}: {dll}")
    finally:
        pe.close()


def remove_staged_vc(root):
    """Remove only PyInstaller's local DLL copies from its newly created staging directory."""
    internal = root / "_internal"
    if is_link(internal):
        raise ValueError("linked runtime directory")
    for path in internal.iterdir():
        if path.name.lower() in runtime_notices.VC_DLLS:
            if is_link(path) or not path.is_file():
                raise ValueError(f"invalid staged DLL: {path.name}")
            path.unlink()


def check_windows_runtime(root):
    # Only Python modules load after the bootloader adds _internal to
    # DLL search paths. Standalone backends also require system imports only.
    binaries = []
    libraries = {}
    executables = {"dst-toolbox.exe", *(f"backend/{tool}.exe" for tool in TOOLS)}
    for path in root.rglob("*"):
        suffix = path.suffix.lower()
        relative = path.relative_to(root).as_posix()
        internal = path.is_relative_to(root / "_internal")
        if (suffix in {".msi", ".msm", ".cab", ".msu"}
                or (suffix == ".exe" and relative not in executables)
                or (suffix in {".pyd", ".dll"} and not internal)
                or (suffix == ".dll" and path.name.lower().startswith(("vcruntime", "msvcp", "concrt")))):
            raise ValueError(f"unexpected Windows runtime payload: {relative}")
        if suffix not in (".exe", ".pyd", ".dll"):
            continue
        if is_link(path) or not path.is_file():
            raise ValueError(f"invalid native file: {path.name}")
        binaries.append(path)
        if suffix == ".dll":
            libraries.setdefault(path.parent, set()).add(path.name.lower())
    shared = libraries.get(root / "_internal", set())
    for path in binaries:
        available = set()
        if path.is_relative_to(root / "_internal"):
            available = shared | libraries.get(path.parent, set())
            available.update(runtime_notices.vc_imports(path.relative_to(root / "_internal").as_posix()))
        check_pe(path, available)


def check_native(root, extra_paths=()):
    """Validate the bundled native executables and reject machine-local paths."""
    check_embedded_paths(root, extra_paths)
    if WINDOWS:
        for tool in TOOLS:
            path = root / "backend" / binary_name(tool)
            if not path.is_file() or is_link(path):
                raise ValueError(f"missing backend: {path.name}")
        check_windows_runtime(root)
        return
    # macOS: validate the final, signed Mach-O files, including indirect Pillow libraries.
    for path in root.rglob("*"):
        if is_link(path) or not path.is_file():
            continue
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


def notices(run, dest, channel):
    dest.mkdir()
    src = run / "src"
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(CLI_ROOT.parent / name, dest / f"dst-toolbox-{name}.txt")
    for name in NATIVE_NOTICES:
        shutil.copyfile(src / name, dest / name.replace("/", "-"))
    if (src / "zlib/LICENSE").is_file():
        shutil.copyfile(src / "zlib/LICENSE", dest / "zlib-LICENSE")
    elif WINDOWS:
        raise FileNotFoundError(f"missing zlib license: {src / 'zlib/LICENSE'}")
    shutil.copyfile(run / "sampler/upstream/LICENSE", dest / "Klei.txt")
    tiny = (run / "sampler/upstream/src/app/scml/tinyxml.h").read_bytes()
    (dest / "TinyXML.txt").write_bytes(tiny[:tiny.index(b"*/") + 2])
    python_licenses = [
        Path(sysconfig.get_path("stdlib")) / "LICENSE.txt",
        Path(sys.base_prefix) / "LICENSE.txt",
        Path(sys.prefix) / "LICENSE.txt",
    ]
    python_license = next((path for path in python_licenses if path.is_file()), None)
    if python_license is None:
        raise FileNotFoundError("Python license file not found")
    shutil.copyfile(python_license, dest / "Python.txt")
    package_notices.collect(dest, WINDOWS, channel=channel)


def freeze(run, output):
    channel = os.environ.get("DST_PACKAGE_CHANNEL", "local-preview")
    if channel not in runtime_notices.DISTRIBUTIONS:
        raise ValueError("unknown package channel")
    if WINDOWS:
        if platform.machine().lower() not in ("amd64", "x86_64"):
            raise SystemExit("Windows x64 required")
    elif (sys.platform, platform.machine()) != ("darwin", "arm64"):
        raise SystemExit("macOS arm64 required")
    python_source.check_interpreter(run, WINDOWS)
    output.mkdir()
    work = run / (output.name + "-work")
    work.mkdir()
    command = [
        sys.executable, "-m", "PyInstaller", "--onedir", "--noconfirm", "--noupx",
    ]
    if not WINDOWS:
        command.extend(["--target-arch", "arm64"])
    for folder in ("tools", "tools/source", "tools/wiki", "tools/verify"):
        command.extend(["--paths", str(SCRIPTS / folder)])
    command.extend([
        "--paths", str(CLI_ROOT / "src"), "--additional-hooks-dir", str(HERE / "hooks"),
        "--specpath", str(work), "--workpath", str(work), "--distpath", str(work / "dist"),
        "--name", "dst-toolbox", str(CLI_ROOT / "bin/dst-toolbox"),
    ])
    subprocess.run(command, cwd=CLI_ROOT, check=True)
    root = work / "dist/dst-toolbox"
    if WINDOWS:
        remove_staged_vc(root)
    (root / "backend").mkdir()
    for tool in TOOLS:
        source = run / "backend" / binary_name(tool)
        target = root / "backend" / binary_name(tool)
        if not source.is_file():
            raise FileNotFoundError(f"missing native backend: {source}")
        if WINDOWS:
            shutil.copyfile(source, target)
        else:
            shutil.copy(source, target)
            # Strip local object paths from debug records on the staged copy only.
            subprocess.run(["strip", "-S", target], check=True)
            subprocess.run(["codesign", "--force", "--sign", "-", target], check=True)
    notices(run, root / "licenses", channel)
    preview = HERE / ("PREVIEW-windows.md" if WINDOWS else "PREVIEW.md")
    shutil.copyfile(runtime_notices.RELEASE_GUIDE if channel == "release" else preview, root / "README.md")
    for name in ("scml/demo.scml", "scml/rig.scml", "scml/art/body.png", "scml/art/spark.png",
                 "animation/crystal.json", "animation/swap_crystal.json", "animation/dim.png",
                 "animation/lit.png", "animation/held.png"):
        target = root / "examples" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CLI_ROOT / "examples" / name, target)
    check_native(root, (run, output))
    files, links = inventory(root)
    source_archives = sorted(run.glob("*.tar.gz"))
    if not source_archives:
        raise ValueError("native source archives are missing from the run directory")
    manifest = {
        "cli_version": __version__, "platform": PLATFORM, "channel": channel,
        "python": platform.python_version(), "python_source": python_source.locked(WINDOWS),
        "build_packages": {d.name.lower(): d.version for d in metadata.distributions()},
        "packages": {name: metadata.version(name) for name in package_notices.RUNTIME_WHEELS},
        "native_sources": {f.name: digest(f) for f in source_archives},
        "sampler": json.loads((SAMPLER / "upstream.lock.json").read_text(encoding="utf-8"))["commit"],
        "components": "licenses/components.json",
        "files": files, "links": links,
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return root


def _archive_zip(root, path):
    with ZipFile(path, "x", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        entries = [(ARCHIVE_ROOT + "/", root, True)]
        for item in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
            relative = item.relative_to(root).as_posix()
            entries.append((f"{ARCHIVE_ROOT}/{relative}{'/' if item.is_dir() else ''}", item, item.is_dir()))
        for name, item, is_dir in entries:
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            mode = 0o40755 if is_dir else (0o100755 if item.suffix.lower() == ".exe" else 0o100644)
            info.external_attr = (mode << 16) | (0x10 if is_dir else 0)
            info.compress_type = ZIP_STORED if is_dir else ZIP_DEFLATED
            data = b"" if is_dir else item.read_bytes()
            archive.writestr(info, data, compress_type=info.compress_type,
                             compresslevel=None if is_dir else 9)


def archive(root, output):
    path = output / (STEM + ARCHIVE_SUFFIX)
    if WINDOWS:
        _archive_zip(root, path)
    else:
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
    (output / "SHA256SUMS").write_text(f"{digest(path)}  {path.name}\n", encoding="utf-8")
    print(path)


if __name__ == "__main__":
    build, destination = map(Path, sys.argv[1:])
    archive(freeze(build, destination), destination)
