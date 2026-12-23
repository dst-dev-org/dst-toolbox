"""Fetch the locked subset of ds_mod_tools into a fresh build directory."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SOURCE = "https://raw.githubusercontent.com/kleientertainment/ds_mod_tools"


def fetch(destination):
    lock = json.loads((ROOT / "upstream.lock.json").read_text())
    destination.mkdir()
    for path, expected in lock["blobs"].items():
        url = f"{SOURCE}/{lock['commit']}/{path}"
        try:
            data = subprocess.check_output(["curl", "-fsSL", "--retry", "3", "--max-time", "30", url])
        except subprocess.CalledProcessError as exc:
            raise SystemExit(f"Cannot fetch {url}. Check connectivity and retry in a new build directory.") from exc
        if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != expected:
            raise SystemExit(f"Unexpected source bytes at {url}. Check upstream.lock.json before retrying.")
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


if __name__ == "__main__":
    fetch(Path(sys.argv[1]))
