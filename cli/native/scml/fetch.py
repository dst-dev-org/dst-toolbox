"""Prepare the locked SCML subset for both compilation and source delivery."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
SOURCE = "https://raw.githubusercontent.com/kleientertainment/ds_mod_tools"

# Exclude the old MSVC-only compatibility code, keeping the non-MSVC include
# on line 33 and all line numbers. Only apply to the exact original blobs.
EXCLUDE = {
    "src/app/scml/XML_Helpers.cpp": set(range(5, 35)) - {33},
    "src/app/scml/XML_Helpers.h": set(range(28, 32)),
}


def download(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                return response.read()
        except (OSError, urllib.error.URLError) as exc:
            if attempt == 3:
                raise SystemExit(
                    f"Cannot fetch {url}. Check connectivity and retry in a new build directory."
                ) from exc
            time.sleep(2 ** attempt)


def checksums(name):
    rows = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return {path: digest for digest, path in (line.split("  upstream/") for line in rows)}


def locks():
    upstream = json.loads((ROOT / "upstream.lock.json").read_bytes())
    original = checksums("upstream.sha256")
    filtered = checksums("filtered.sha256")
    if original.keys() != upstream["blobs"].keys() or filtered.keys() != EXCLUDE.keys():
        raise ValueError("Inconsistent SCML source locks")
    if any(filtered[path] == original[path] for path in EXCLUDE):
        raise ValueError("Filtered SCML lock must exclude the original compatibility code")
    return upstream, original, original | filtered


def verify_filtered(source):
    """CMake also accepts the clean source directory directly, without fetching."""
    _, _, expected = locks()
    for path, digest in expected.items():
        if hashlib.sha256((source / path).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected filtered SCML source: {path}")


def fetch(destination, source=None):
    """Never modify the source cache, or write excluded lines to the output."""
    upstream, original, expected = locks()
    destination.mkdir()
    for path, blob in upstream["blobs"].items():
        data = (source / path).read_bytes() if source else download(f"{SOURCE}/{upstream['commit']}/{path}")
        digest = hashlib.sha256(data).hexdigest()
        # Only a locked, prefiltered local file can omit the original Git blob check.
        replay = source is not None and path in EXCLUDE and digest == expected[path]
        if not replay:
            actual = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            if actual != blob or digest != original[path]:
                raise ValueError(f"Unexpected original SCML source: {path}")
            if path in EXCLUDE:
                lines = enumerate(data.splitlines(keepends=True), 1)
                data = b"".join(b"\n" if i in EXCLUDE[path] else line for i, line in lines)
                if hashlib.sha256(data).hexdigest() != expected[path]:
                    raise ValueError(f"Incorrectly filtered SCML source: {path}")
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--from-upstream", type=Path, default=os.getenv("DST_SCML_UPSTREAM") or None)
    mode.add_argument("--verify-filtered", action="store_true")
    args = parser.parse_args()
    try:
        if args.verify_filtered:
            verify_filtered(args.directory)
        else:
            fetch(args.directory, args.from_upstream)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
