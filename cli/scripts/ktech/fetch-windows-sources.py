"""Fetch and verify the four source archives used by the Windows ktools build."""

import hashlib
import json
from pathlib import Path
import shutil
import sys
import tarfile
import time
import urllib.error
import urllib.request


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(url, destination, expected):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and digest(destination) == expected:
        return
    partial = destination.with_name(destination.name + ".part")
    partial.unlink(missing_ok=True)
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "dst-toolbox-build"})
            with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
            actual = digest(partial)
            if actual != expected:
                raise ValueError(f"unexpected source bytes: {actual}")
            partial.replace(destination)
            return
        except (OSError, urllib.error.URLError, ValueError) as exc:
            partial.unlink(missing_ok=True)
            if attempt == 3:
                raise SystemExit(f"Cannot fetch {url}: {exc}") from exc
            time.sleep(2 ** attempt)


def extract(archive, destination):
    if destination.exists():
        if any(destination.iterdir()):
            return
        destination.rmdir()
    staging = destination.with_name(destination.name + ".extract")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        if not members:
            raise SystemExit(f"unexpected archive layout: {archive.name}")
        root = members[0].name.split("/", 1)[0] + "/"
        for member in members:
            if member.name + "/" == root:
                continue
            if not member.name.startswith(root):
                raise SystemExit(f"archive member outside its root: {member.name}")
            member.name = member.name[len(root):]
            if not member.name:
                continue
            if member.islnk() or member.issym():
                raise SystemExit(f"linked archive member is not allowed: {member.name}")
            tar.extract(member, staging, filter="data")
    staging.rename(destination)


def main():
    cache, lock_path, destination = (Path(value).resolve() for value in sys.argv[1:4])
    lock = json.loads(lock_path.read_text(encoding="utf-8"))["sources"]
    destination.mkdir(parents=True, exist_ok=True)
    for name, source in lock.items():
        archive = cache / (name + ".tar.gz")
        fetch(source["url"], archive, source["sha256"])
        actual = digest(archive)
        if actual != source["sha256"]:
            archive.unlink(missing_ok=True)
            raise SystemExit(f"unexpected source bytes for {name}: {actual}")
        extract(archive, destination / name)
        print(f"{name}: sha256 verified ({actual})")


if __name__ == "__main__":
    main()
