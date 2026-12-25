"""Deterministic fixes for two GNU-on-Windows ImageMagick 7.1.2-18 build defects."""

import argparse
from pathlib import Path
import subprocess


def header(root):
    root = Path(root).resolve()
    xml = (root / "config" / "thresholds.xml").read_bytes()
    lines = xml.splitlines()
    output = [
        b"/* Modified by DST Wiki contributors, 2026-12-25: generate static Windows thresholds. */",
        b"static const char *const", b"  BuiltinMap=",
    ]
    for index, line in enumerate(lines):
        escaped = line.replace(b"\\", b"\\\\").replace(b'"', b'\\"')
        suffix = b";" if index == len(lines) - 1 else b""
        output.append(b'    "' + escaped + b'\\n"' + suffix)
    output.append(b";")
    target = root / "MagickCore" / "threshold-map.h"
    target.write_bytes(b"\n".join(output) + b"\n")
    print(f"threshold-map.h: generated {len(lines)} literal lines")


def archive(root, ar, ranlib):
    root = Path(root).resolve()
    path = root / "MagickCore" / ".libs" / "libMagickCore-7.Q16HDRI.a"
    names = set(subprocess.check_output([ar, "t", str(path)], text=True).splitlines())
    loose = sorted(
        item
        for folder in ("MagickCore", "coders", "filters")
        for item in (root / folder).glob("*.o")
    )
    missing = [item for item in loose if item.name not in names]
    if missing:
        response = path.parent / "magickcore-missing.rsp"
        response.write_text(
            "\n".join(item.relative_to(root).as_posix() for item in missing) + "\n", encoding="ascii"
        )
        subprocess.run([ar, "r", str(path), "@" + str(response)], cwd=root, check=True)
    subprocess.run([ranlib, str(path)], check=True)
    received = set(subprocess.check_output([ar, "t", str(path)], text=True).splitlines())
    expected = {item.name for item in loose}
    if received != expected:
        raise SystemExit(f"archive members differ after repair: missing={len(expected - received)} extra={len(received - expected)}")
    print(f"MagickCore archive: {len(received)} objects ({len(missing)} appended after Windows command-line truncation)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fix_header = commands.add_parser("header")
    fix_header.add_argument("root", type=Path)
    fix_archive = commands.add_parser("archive")
    fix_archive.add_argument("root", type=Path)
    fix_archive.add_argument("ar")
    fix_archive.add_argument("ranlib")
    args = parser.parse_args()
    if args.command == "header":
        header(args.root)
    else:
        archive(args.root, args.ar, args.ranlib)


if __name__ == "__main__":
    main()
