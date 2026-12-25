"""Host-independent checks of the native build entry points."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1] / "scripts/package"
sys.path.insert(0, str(PACKAGE))
import apply_patch
import build_fullmoon


class BuildTools(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_hunk_body_can_look_like_a_file_header(self):
        file = self.root / "file"
        file.write_bytes(b"-- comment\nkeep\nold\n")
        diff = self.root / "demo.patch"
        diff.write_bytes(b"--- a/file\n+++ b/file\n@@ -1 +1 @@\n--- comment\n+++ new\n"
                         b"@@ -3 +3 @@\n-old\n+ok\n")
        self.assertEqual(apply_patch.apply(self.root, diff), 1)
        self.assertEqual(file.read_bytes(), b"++ new\nkeep\nok\n")

    def test_bad_hunk_lengths_and_unsupported_markers(self):
        for body in ([b"-old"], [b"-one", b"-two", b"+new"], [b"-old", b"+new", b"+extra"],
                     [b" old", b"\\ No newline at end of file"]):
            with self.subTest(body=body), self.assertRaises(SystemExit):
                apply_patch.parse_hunk([b"@@ -1 +1 @@", *body], 0, "demo")

    def test_windows_probe_links_a_binary_with_selected_gcc(self):
        gcc = self.root / "bin/gcc.exe"
        gcc.parent.mkdir()
        gcc.touch()
        calls = []

        def run(args, **options):
            calls.append(args)
            if "-o" in args:
                Path(args[args.index("-o") + 1]).write_bytes(b"ok")

        with patch.dict(os.environ, MINGW_ROOT=str(self.root)), patch.object(subprocess, "run", run):
            build_fullmoon.probe_windows(self.root)
        self.assertEqual([args[0] for args in calls], ["cargo", "rustc"])
        self.assertEqual(calls[0][1], calls[1][1])
        self.assertIn("x86_64-pc-windows-gnu", calls[1])
        self.assertIn(f"linker={gcc}", calls[1])
        self.assertEqual(list(self.root.iterdir()), [gcc.parent])

    def test_native_reuse_map_path_is_one_linker_argument(self):
        target = self.root / "native, reuse"
        with patch.dict(os.environ, MINGW_ROOT=str(self.root)), patch.object(build_fullmoon, "linker"), \
                patch.object(sys, "platform", "win32"), patch.object(subprocess, "run") as run, \
                patch.object(build_fullmoon.shutil, "copy"):
            build_fullmoon.build(target)
        flags = [v.removeprefix("link-arg=") for v in map(str, run.call_args.args[0]) if v.startswith("link-arg=")]
        self.assertEqual(flags, ["-Xlinker", "-Map", "-Xlinker", str(target / "cargo/fullmoon-dst.map")])

    def test_missing_windows_linker_is_local(self):
        with patch.dict(os.environ, MINGW_ROOT=str(self.root)), patch.object(subprocess, "run") as run:
            with self.assertRaises(FileNotFoundError):
                build_fullmoon.probe_windows(self.root)
            run.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "macOS SDK selection")
    def test_sdk_failure_stops_before_install(self):
        for name, body in {
            "uv": '[[ -z ${PYTHONPATH+x} && -z ${PYTHONHOME+x} && -z ${PYTHONOPTIMIZE+x} && -z ${VIRTUAL_ENV+x} ]] || exit 9\n'
                  'if [[ "$1" = venv ]]; then mkdir -p "$4/bin"; ln -s /usr/bin/true "$4/bin/python"; else touch installed; fi',
            "xcrun": "touch sdk-failed; exit 1",
        }.items():
            exe = self.root / name
            exe.write_text("#!/bin/bash\n" + body + "\n", encoding="utf-8")
            exe.chmod(0o755)
        env = dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"], CMAKE="/usr/bin/true",
                   UV=str(self.root / "uv"), PYTHONPATH="bad", PYTHONHOME="bad", PYTHONOPTIMIZE="1", VIRTUAL_ENV="bad")
        result = subprocess.run(["bash", PACKAGE / "build-macos.sh", self.root / "build"],
                                cwd=self.root, env=env, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue((self.root / "sdk-failed").is_file())
        self.assertFalse((self.root / "installed").exists())
