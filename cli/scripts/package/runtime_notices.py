"""Map frozen CPython and wheel binaries to notices in the archive.

Reference texts don't establish binary provenance or redistribution rights.
Keep review flags independent of the packaging channel.
"""

import hashlib
import json
from pathlib import Path

LICENSES = Path(__file__).resolve().parents[2] / "licenses"
RELEASE_GUIDE = Path(__file__).with_name("RELEASE.md")
DISTRIBUTIONS = {"local-preview": "internal-preview-only", "release": "release"}
RAW = "https://raw.githubusercontent.com/"
PBS = RAW + "astral-sh/python-build-standalone/20261201/"
VC_MINIMUM = "14.44.35211.0"
VC_DLLS = ("vcruntime140.dll", "vcruntime140_1.dll")
VC_PROBE = Path(__file__).with_name("check-vc.ps1")
# SHA-256 covers the exact notice bytes, not the archive or binary.
REFERENCES = {
    "OpenSSL-3": (
        RAW + "openssl/openssl/openssl-3.5.10/LICENSE.txt",
        "7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a",
    ),
    "libffi": (
        RAW + "libffi/libffi/v3.8.2/LICENSE",
        "17b64dc60f3b6897a60f971e288b973f655c2edcdf08b25f3c3dd5549857881c",
    ),
    "Expat": (
        RAW + "libexpat/libexpat/R_2_11_0/expat/COPYING",
        "31b15de82aa19a845156169a17a5488bf597e561b2c318d159ed583139b25e87",
    ),
    "mpdecimal": (
        "https://www.bytereef.org/software/mpdecimal/releases/mpdecimal-4.0.0.tar.gz#mpdecimal-4.0.0/COPYRIGHT.txt",
        "2713324211652ce4a60e6e21e54f9dc3004299e591b0933a352f1a89c5fb53c2",
    ),
    "bzip2": (
        "https://sourceware.org/pub/bzip2/bzip2-1.0.8.tar.gz#bzip2-1.0.8/LICENSE",
        "c6dbbf828498be844a89eaa3b84adbab3199e342eb5cb2ed2f0d4ba7ec0f38a3",
    ),
    "liblzma": (
        RAW + "tukaani-project/xz/v5.8.4/COPYING.0BSD",
        "0b01625d853911cd0e2e088dcfb743261034a091bb379246cb25a14cc4c74bf1",
    ),
    "libyaml": (
        RAW + "yaml/libyaml/0.2.5/License",
        "c40112449f254b9753045925248313e9270efa36d226b22d82d4cc6c43c57f29",
    ),
    "sqlite": (
        PBS + "LICENSE.sqlite.txt",
        "38bef3d28b24f145ea293bd3b6eb4b20396982abc8303128fb493986ea5bc719",
    ),
    "zlib": (
        PBS + "LICENSE.zlib.txt",
        "e32ff4e00d9d94930537635291da39e7e612703334bf6fde8c7f1686fe8a45a2",
    ),
    "zlib-ng": (
        RAW + "zlib-ng/zlib-ng/2.3.3/LICENSE.md",
        "6c9f0d975b41afaa34d22f55bb8986ce69e5cb7ad327cb2b28820cd425edf5ee",
    ),
}

# PBS 20260728 cpython-windows/build.py clones the branch, then pins this checkout.
WINDOWS_LIBFFI = "16fad4855b3d8c03b5910e405ff3a04395b39a98"
WINDOWS_REFERENCES = {
    "libffi": (
        RAW + f"python/cpython-source-deps/{WINDOWS_LIBFFI}/LICENSE",
        "a61d06e8f7be57928e71e800eb9273b05cb8868c484108afe41e4305bb320dde",
    ),
    "OpenSSL-3": (RAW + "openssl/openssl/openssl-3.5.7/LICENSE.txt", REFERENCES["OpenSSL-3"][1]),
    "Expat": (RAW + "python/cpython/v3.13.14/Modules/expat/COPYING", REFERENCES["Expat"][1]),
    "liblzma": (RAW + "tukaani-project/xz/v5.8.3/COPYING.0BSD", REFERENCES["liblzma"][1]),
    "sqlite": (PBS.replace("20261201", "20260728") + "LICENSE.sqlite.txt", REFERENCES["sqlite"][1]),
    "zlib": (RAW + "madler/zlib/v1.3.2/LICENSE", REFERENCES["zlib"][1]),
}

# The pinned Pillow wheel consolidates its native library notices in a single file.
RUNTIME_WHEELS = ("pyinstaller", "pillow", "defusedxml", "pyyaml")
PROVIDER_TEXTS = {
    "CPython": "Python.txt",
    "pillow": "wheels/pillow/licenses/LICENSE",
    "pyyaml": "wheels/pyyaml/licenses/LICENSE",
}
EXTENSIONS = {
    "_bz2": "bzip2", "_ctypes": "libffi", "_decimal": "mpdecimal", "_hashlib": "OpenSSL-3",
    "_lzma": "liblzma", "_sqlite3": "sqlite", "_ssl": "OpenSSL-3", "pyexpat": "Expat",
}


def known_files(windows):
    """Only allow the expected CPython 3.13 ABI and reviewed wheel paths."""
    suffix = ".cp313-win_amd64.pyd" if windows else ".cpython-313-darwin.so"
    files = {"base_library.zip": ["CPython"], "yaml/_yaml" + suffix: ["pyyaml", "libyaml"]}
    for module in ("_imaging", "_imagingcms", "_imagingft"):
        files["PIL/" + module + suffix] = ["pillow"]
    if windows:
        # Pillow 13.0.0 embeds zlib-ng in these two extensions on x64.
        # CPython 3.13 uses ordinary zlib, as does the separate ktools build.
        for module in ("_imaging", "_imagingft"):
            files["PIL/" + module + suffix].append("zlib-ng")
        files.update({
            "python313.dll": ["CPython", "zlib"], "python3.dll": ["CPython"],
            "libcrypto-3-x64.dll": ["OpenSSL-3"], "libssl-3-x64.dll": ["OpenSSL-3"],
            "libffi-8.dll": ["libffi"], "sqlite3.dll": ["sqlite"],
        })
        for module in ("_asyncio", "_elementtree", "_multiprocessing", "_overlapped", "_queue",
                       "_socket", "_uuid", "_wmi", "_zoneinfo", "select", "unicodedata", "winsound"):
            files[module + ".pyd"] = ["CPython"]
        for module, reference in EXTENSIONS.items():
            files[module + ".pyd"] = ["CPython", reference]
    else:
        # The macOS python-build-standalone interpreter includes these extensions statically.
        files["libpython3.13.dylib"] = ["CPython", *sorted(set(EXTENSIONS.values()))]
        for name in ("libXau.6", "libbrotlicommon.1.2.0", "libbrotlidec.1.2.0", "libfreetype.6",
                     "libharfbuzz.0", "libjpeg.62.4.0", "liblcms2.2", "liblzma.5", "libopenjp2.2.5.4",
                     "libpng16.16", "libtiff.6", "libxcb.1.1.0", "libz.1.3.1.zlib-ng"):
            files["PIL/.dylibs/" + name + ".dylib"] = ["pillow"]
        files["PIL/.dylibs/libz.1.3.1.zlib-ng.dylib"].append("zlib-ng")
    return {key.lower(): value for key, value in files.items()} if windows else files


def vc_imports(relative):
    """Allowed imports of the audited CPython and wheel files, relative to _internal."""
    key = relative.lower()
    if key in ("python3.dll", "base_library.zip") or key not in known_files(True):
        return ()
    return VC_DLLS if key == "_wmi.pyd" else VC_DLLS[:1]


def _external_vc(root, files, copy):
    probe = root / VC_PROBE.name
    if copy:
        with probe.open("xb") as stream:
            stream.write(VC_PROBE.read_bytes())
    if probe.is_symlink() or not probe.is_file() or probe.read_bytes() != VC_PROBE.read_bytes():
        raise ValueError("unexpected VC prerequisite probe")
    return {
        "architecture": "x64", "minimum": VC_MINIMUM, "probe": probe.name,
        "dlls": list(VC_DLLS), "download": "https://aka.ms/vc14/vc_redist.x64.exe",
        "allowed_imports": {name: list(dlls) for name in files
                            if (dlls := vc_imports(name.removeprefix("_internal/")))},
    }


def runtime_files(root, windows):
    internal = root / "_internal"
    known = known_files(windows)
    files = {}
    for path in sorted(internal.rglob("*")):
        if path.is_dir():
            continue
        key = path.relative_to(internal).as_posix()
        if not windows and path.is_symlink():
            # PyInstaller also exposes Pillow's dylibs through top-level aliases.
            target = "PIL/.dylibs/" + path.name
            if key != path.name or path.readlink().as_posix() != target or not path.is_file():
                raise ValueError(f"unexpected runtime alias: {key}")
            key = target
        if windows:
            key = key.lower()
        if key not in known:
            raise ValueError(f"unmapped runtime file: {key}")
        files[path.relative_to(root).as_posix()] = known[key]
    interpreter = "python313.dll" if windows else "libpython3.13.dylib"
    if not (internal / interpreter).is_file():
        raise ValueError("missing runtime interpreter")
    return files


def _report(root, windows, *, copy, channel):
    if channel not in DISTRIBUTIONS:
        raise ValueError("unknown package channel")
    files = runtime_files(root, windows)
    dest = root / "licenses"
    references = REFERENCES | WINDOWS_REFERENCES if windows else REFERENCES
    components = {}
    for name in sorted({item for row in files.values() for item in row}):
        if name in PROVIDER_TEXTS:
            filename = PROVIDER_TEXTS[name]
            record = {"source": "build interpreter" if name == "CPython" else "locked wheel"}
        else:
            url, _ = references[name]
            filename = ("runtime-libffi-windows.txt" if windows and name == "libffi"
                        else f"runtime-{name}.txt")
            if copy:
                (dest / filename).write_bytes((LICENSES / filename).read_bytes())
            record = {"reference_url": url, "review_required": True}
        path = dest / filename
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise ValueError(f"missing runtime notice: {filename}")
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        if name in references and checksum != references[name][1]:
            raise ValueError(f"runtime notice checksum mismatch: {filename}")
        components[name] = {**record, "texts": [filename], "text_sha256": checksum}
    report = {"files": files, "components": components, "distribution": DISTRIBUTIONS[channel]}
    if windows:
        report["external"] = {"MSVC": _external_vc(root, files, copy)}
    return report


def collect(root, windows, *, channel="local-preview"):
    return _report(root, windows, copy=True, channel=channel)


def verify(root, manifest, windows):
    """Rebuild the mapping from the extracted archive. Do not trust its declared file list."""
    channel = manifest.get("channel")
    if not isinstance(channel, str) or manifest.get("components") != "licenses/components.json":
        raise ValueError("invalid package notice metadata")
    report = json.loads((root / "licenses/components.json").read_bytes())
    packages = manifest.get("packages", {})
    build = manifest.get("build_packages", {})
    if (set(packages) != set(RUNTIME_WHEELS) or set(report.get("wheels", {})) != set(packages)
            or any(not version or build.get(name) != version for name, version in packages.items())):
        raise ValueError("runtime package versions do not match the build")
    if report.get("runtime") != _report(root, windows, copy=False, channel=channel):
        raise ValueError("runtime notices do not match the archive")
    if channel == "release" and (root / "README.md").read_bytes() != RELEASE_GUIDE.read_bytes():
        raise ValueError("incorrect release README")
