"""Bind trusted local C++ reuse to a revision and the files used by packaging."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from bundle import CLI_ROOT, NATIVE_NOTICES, digest, is_link

FILES = (
    "backend/ktech.exe", "backend/krane.exe", "backend/klei-scml-stage.exe",
    *("src/" + name for name in NATIVE_NOTICES), "src/zlib/LICENSE",
    "sampler/upstream/LICENSE", "sampler/upstream/src/app/scml/tinyxml.h",
    "src/ktools/test/src/minimap_data.xml", "src/ktools/test/src/minimap_atlas.png",
    "src/ktools/test/src/minimap_atlas.tex",
)
RECEIPT = "native-receipt.json"


def identity():
    repo = CLI_ROOT.parent
    if (repo / ".git").exists():
        if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=repo):
            return None, None
        ids = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=repo, text=True).split()
    else:
        # handoff builds a verified git archive outside the original worktree.
        ids = os.environ.get("DST_HANDOFF_SOURCE", "").split()
    if len(ids) != 2 or not all(re.fullmatch("[0-9a-f]{40}", oid) for oid in ids):
        return None, None
    return tuple(ids)


def metadata(run, revision, tree):
    if not revision or not tree:
        raise ValueError("native reuse requires a clean source revision")
    files = {}
    for name in FILES:
        path = run / name
        if is_link(path) or not path.is_file():
            raise ValueError(f"missing or redirected native input: {name}")
        files[name] = digest(path)
    return {"revision": revision, "tree": tree, "files": files}


def source_id():
    revision, tree = identity()
    return f"{revision}:{tree}" if revision else "unversioned"


def record(run, started):
    if started != source_id():
        raise ValueError("source changed during native build")
    if started == "unversioned":
        print("Unversioned or modified source: native reuse disabled.")
        return
    info = metadata(run, *started.split(":"))
    with (run / RECEIPT).open("x", encoding="utf-8") as stream:
        json.dump(info, stream, sort_keys=True, indent=2)


def reuse(native, run):
    path = native / RECEIPT
    if is_link(path):
        raise ValueError("redirected native receipt")
    info = json.loads(path.read_bytes())
    if info != metadata(native, *identity()):
        raise ValueError("native receipt mismatch")
    # Snapshot only the three binaries, notices and atlas fixture. No junction
    # back to a previous build, and no implicit reuse of the Rust executable.
    for name in FILES:
        target = run / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with (native / name).open("rb") as source, target.open("xb") as dest:
            shutil.copyfileobj(source, dest)
        if digest(target) != info["files"][name]:
            raise ValueError(f"native input changed during copy: {name}")


if __name__ == "__main__":
    try:
        if sys.argv[1] == "identity":
            print(source_id())
        elif sys.argv[1] == "record":
            record(Path(sys.argv[2]), sys.argv[3])
        elif sys.argv[1] == "reuse":
            reuse(Path(sys.argv[2]), Path(sys.argv[3]))
        else:
            raise SystemExit("Expected identity, record or reuse")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Native receipt check failed: {exc}") from None
