"""Make a disposable build tree that uses the supplied, filtered source tar files."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import tomllib


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prepare_native(work, inputs, scripts):
    cache = work / "native"
    cache.mkdir()
    lock = scripts / "ktech/windows-sources.lock.json"
    mac = scripts / "ktech/build-macos.sh"
    recipe = mac.read_bytes()
    doc = json.loads(lock.read_bytes())
    sources = json.loads((scripts / "package/corresponding/sources.lock.json").read_bytes())
    for name, row in doc["sources"].items():
        key = f"native/{name}.tar"
        data = (inputs / key).read_bytes()
        if digest(data) != sources[key]["tar_sha256"] or row["sha256"] != sources[key]["sha256"]:
            raise ValueError(f"invalid native source: {name}")
        compressed = gzip.compress(data, mtime=0)
        (cache / f"{name}.tar.gz").write_bytes(compressed)
        old, new = row["sha256"], digest(compressed)
        if name != "zlib":
            if recipe.count(old.encode()) != 1:
                raise ValueError("macOS recipe changed")
            recipe = recipe.replace(old.encode(), new.encode())
        row["sha256"] = new
    mac.write_bytes(recipe)
    lock.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def prepare_cargo(work, inputs):
    home = work / "cargo"
    vendor = home / "vendor"
    vendor.mkdir(parents=True)
    lock = work / "project/scripts/fullmoon-dst/Cargo.lock"
    for package in tomllib.loads(lock.read_text(encoding="utf-8"))["package"]:
        if "checksum" not in package:
            continue
        name = package["name"] + "-" + package["version"]
        archive = inputs / "cargo" / (name + ".crate")
        if digest(archive.read_bytes()) != package["checksum"]:
            raise ValueError(f"invalid Cargo input: {name}")
        with tarfile.open(archive) as source:
            source.extractall(vendor, filter="data")
        root = vendor / name
        hashes = {f.relative_to(root).as_posix(): digest(f.read_bytes())
                  for f in root.rglob("*") if f.is_file()}
        (root / ".cargo-checksum.json").write_text(json.dumps({
            "package": package["checksum"], "files": hashes,
        }), encoding="utf-8")
    (home / "config.toml").write_text(
        '[source.crates-io]\nreplace-with="local"\n[source.local]\ndirectory=' +
        json.dumps(str(vendor)) + '\n', encoding="utf-8")


def prepare(inputs, work):
    """Run only after verifying the archive using a trusted checkout."""
    if work.is_relative_to(inputs) or any(c in str(work) for c in " ,"):
        raise ValueError("use a new directory outside the sources without spaces or commas")
    files = json.loads((inputs / "sources.json").read_bytes())["sha256"]
    work.mkdir()
    for name, expected in files.items():
        if Path(name).is_absolute() or ".." in Path(name).parts or ":" in name or "\\" in name:
            raise ValueError(f"invalid source name: {name}")
        source = inputs / name
        if not source.resolve().is_relative_to(inputs):
            raise ValueError(f"unexpected source link: {name}")
        if digest(source.read_bytes()) != expected:
            raise ValueError(f"source mismatch: {name}")
        if name.startswith(("project/", "scml/")):
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, target)
            if name.endswith(".sh"):
                target.chmod(0o755)
    prepare_native(work, inputs, work / "project/cli/scripts")
    prepare_cargo(work, inputs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    prepare(Path(__file__).resolve().parents[5], parser.parse_args().work.resolve())
