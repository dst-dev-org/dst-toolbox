'''Apply the repository's exact unified diffs without a POSIX patch executable.'''

import argparse
import re
from pathlib import Path


def parse_hunk(lines, index, relative):
    header = re.fullmatch(rb"@@ -([0-9]+)(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@(?: .*)?", lines[index])
    if not header:
        raise SystemExit(f"invalid hunk header in {relative}")
    old_start = int(header[1])
    old_count, new_count = int(header[2] or 1), int(header[3] or 1)
    index += 1
    changes = []
    old_left, new_left = old_count, new_count
    # A removed Lua comment can start with "--- " in a unified diff.
    while index < len(lines) and (old_left > 0 or new_left > 0):
        line = lines[index]
        if line[:1] == b"\\":
            raise SystemExit(f"no-newline marker is not supported in {relative}")
        tag, text = line[:1], line[1:]
        if tag not in (b" ", b"+", b"-"):
            raise SystemExit(f"invalid hunk body in {relative}")
        old_left -= tag != b"+"
        new_left -= tag != b"-"
        changes.append((tag, text))
        index += 1
    if not old_count or old_left or new_left:
        raise SystemExit(f"hunk line count mismatch in {relative} near line {old_start}")
    if index < len(lines) and not (lines[index].startswith((b"@@ ", b"--- ", b"diff --git "))
                                   or (index == len(lines) - 1 and not lines[index])):
        raise SystemExit(f"unexpected line after hunk in {relative}")
    return old_start, changes, index


def apply(root, patch_path, strip=1):
    root, patch_path = Path(root).resolve(), Path(patch_path).resolve()
    raw = patch_path.read_bytes()
    if b"\r\n" in raw:
        raise SystemExit(f"patch must use LF line endings: {patch_path.name}")
    lines = raw.split(b"\n")
    index = 0
    changed = 0
    while index < len(lines):
        if not lines[index].startswith(b"--- "):
            index += 1
            continue
        if index + 1 == len(lines) or not lines[index + 1].startswith(b"+++ "):
            raise SystemExit("missing new file header")
        old_header = lines[index][4:].split(b"\t", 1)[0].decode("utf-8")
        new_header = lines[index + 1][4:].split(b"\t", 1)[0].decode("utf-8")
        if old_header == "/dev/null" or new_header == "/dev/null":
            raise SystemExit("file creation/deletion is not supported")
        parts_old, parts_new = old_header.split("/"), new_header.split("/")
        if parts_old[strip:] != parts_new[strip:]:
            raise SystemExit("patch renames a file; refusing an implicit move")
        if len(parts_new) <= strip:
            raise SystemExit("patch path is too short for strip count")
        relative = "/".join(parts_new[strip:])
        target = (root / relative).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise SystemExit(f"patch target is missing or outside root: {relative}")
        original = target.read_bytes()
        eol = b"\r\n" if b"\r\n" in original else b"\n"
        document = original.splitlines(keepends=True)
        content = [line.rstrip(b"\r\n") for line in document]
        output, cursor, index = [], 0, index + 2
        hunks = 0
        while index < len(lines) and lines[index].startswith(b"@@ "):
            old_start, changes, index = parse_hunk(lines, index, relative)
            old = [text for tag, text in changes if tag in (b" ", b"-")]
            candidates = []
            for start in range(cursor, len(document) - len(old) + 1):
                if content[start:start + len(old)] == old:
                    candidates.append(start)
            if not candidates:
                raise SystemExit(f"context not found in {relative} near line {old_start}")
            if len(candidates) != 1:
                raise SystemExit(f"ambiguous context in {relative} near line {old_start}")
            start = candidates[0]
            output.extend(document[cursor:start])
            for tag, text in changes:
                if tag == b" ":
                    output.append(document[start])
                    start += 1
                elif tag == b"-":
                    start += 1
                else:
                    output.append(text + eol)
            cursor = start
            hunks += 1
        if not hunks:
            raise SystemExit(f"no hunks applied to {relative}")
        output.extend(document[cursor:])
        target.write_bytes(b"".join(output))
        changed += 1
    if not changed:
        raise SystemExit(f"no patches found: {patch_path.name}")
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("patches", nargs="+", type=Path)
    parser.add_argument("--strip", type=int, default=1)
    args = parser.parse_args()
    for patch in args.patches:
        print(f"{patch.name}: {apply(args.root, patch, args.strip)} file(s)")


if __name__ == "__main__":
    main()
