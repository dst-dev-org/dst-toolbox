"""Stage a pinned, build-only CPython separately from the developer's Python."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import urllib.request


LOCK = Path(__file__).with_name("python-sources.lock.json")


def locked(windows):
    return json.loads(LOCK.read_bytes())["windows-x64" if windows else "macos-arm64"]


def check_file(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Python source checksum mismatch: {path.name}")


def unpack(archive, destination, record):
    check_file(archive, record["sha256"])
    with tarfile.open(archive, "r:gz") as package:
        package.extractall(destination, filter="data")
    for name, digest in record["files"].items():
        check_file(destination / "python" / name, digest)


def prepare(run, windows):
    record = locked(windows)
    folder = run / "interpreter"
    folder.mkdir()
    archive = folder / "source.tar.gz"
    local = os.environ.get("DST_PYTHON_ARCHIVE")
    if local:
        shutil.copyfile(local, archive)
    else:
        with urllib.request.urlopen(record["url"], timeout=180) as response, archive.open("xb") as dest:
            shutil.copyfileobj(response, dest)
    unpack(archive, folder, record)


def check_interpreter(run, windows):
    record = locked(windows)
    base = run / "interpreter/python"
    if Path(sys.base_prefix).resolve() != base.resolve() or sys.version.split()[0] != record["version"]:
        raise ValueError("build interpreter differs from pinned CPython")
    check_file(base.parent / "source.tar.gz", record["sha256"])
    for name, digest in record["files"].items():
        check_file(base / name, digest)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), sys.platform == "win32")
