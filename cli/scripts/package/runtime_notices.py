"""Map frozen CPython and wheel binaries to notices in the local preview.

Reference texts don't establish binary provenance or redistribution rights.
The preview must retain that distinction, even when every file is known.
"""

import hashlib
import json
from pathlib import Path

LICENSES = Path(__file__).resolve().parents[2] / "licenses"
RAW = "https://raw.githubusercontent.com/"
PBS = RAW + "astral-sh/python-build-standalone/20261201/"
MSVC = "https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170"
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
        RAW + "zlib-ng/zlib-ng/2.2.4/LICENSE.md",
        "6c9f0d975b41afaa34d22f55bb8986ce69e5cb7ad327cb2b28820cd425edf5ee",
    ),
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
        files.update({
            "python313.dll": ["CPython", "zlib"], "python3.dll": ["CPython"],
            "libcrypto-3-x64.dll": ["OpenSSL-3"], "libssl-3-x64.dll": ["OpenSSL-3"],
            "libffi-8.dll": ["libffi"], "sqlite3.dll": ["sqlite"],
            "vcruntime140.dll": ["MSVC"], "vcruntime140_1.dll": ["MSVC"],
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


def _report(root, windows, *, copy):
    files = runtime_files(root, windows)
    dest = root / "licenses"
    components = {}
    for name in sorted({item for row in files.values() for item in row}):
        if name == "MSVC":
            # No assumed right to include Microsoft terms. Keep this an explicit release blocker.
            components[name] = {"texts": [], "source": MSVC, "review_required": True}
            continue
        if name in PROVIDER_TEXTS:
            filename = PROVIDER_TEXTS[name]
            record = {"source": "build interpreter" if name == "CPython" else "locked wheel"}
        else:
            url, _ = REFERENCES[name]
            filename = f"runtime-{name}.txt"
            if copy:
                (dest / filename).write_bytes((LICENSES / filename).read_bytes())
            record = {"reference_url": url, "review_required": True}
        path = dest / filename
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise ValueError(f"missing runtime notice: {filename}")
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        if name in REFERENCES and checksum != REFERENCES[name][1]:
            raise ValueError(f"runtime notice checksum mismatch: {filename}")
        components[name] = {**record, "texts": [filename], "text_sha256": checksum}
    return {"files": files, "components": components, "distribution": "internal-preview-only"}


def collect(root, windows):
    return _report(root, windows, copy=True)


def verify(root, manifest, windows):
    """Rebuild the mapping from the extracted archive. Do not trust its declared file list."""
    if manifest.get("channel") != "local-preview" or manifest.get("components") != "licenses/components.json":
        raise ValueError("invalid preview notice metadata")
    report = json.loads((root / "licenses/components.json").read_bytes())
    packages = manifest.get("packages", {})
    build = manifest.get("build_packages", {})
    if (set(packages) != set(RUNTIME_WHEELS) or set(report.get("wheels", {})) != set(packages)
            or any(not version or build.get(name) != version for name, version in packages.items())):
        raise ValueError("runtime package versions do not match the build")
    if report.get("runtime") != _report(root, windows, copy=False):
        raise ValueError("runtime notices do not match the archive")
