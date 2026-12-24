"""Packaging contracts shared by source builds and the cross-platform handoff."""

import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1] / "scripts/package"
sys.path.insert(0, str(PACKAGE))
import apply_patch
import bundle
import package_notices


class Packaging(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_bootloader_cannot_use_internal_libraries(self):
        (self.root / "_internal").mkdir()
        (self.root / "_internal/python313.dll").touch()
        exe = self.root / "dst-toolbox.exe"
        exe.touch()
        with patch.object(bundle, "check_pe") as check:
            bundle.check_windows_runtime(self.root)
        check.assert_any_call(exe, set())

    def test_optional_api_sets_require_delay_import(self):
        entry = SimpleNamespace(dll=b"EXT-MS-WIN-test-l1-1-0.DLL")
        pe = SimpleNamespace(FILE_HEADER=SimpleNamespace(Machine=0x8664),
                             OPTIONAL_HEADER=SimpleNamespace(Magic=0x20B),
                             DIRECTORY_ENTRY_IMPORT=[entry], close=lambda: None,
                             parse_data_directories=lambda **_: None)
        module = SimpleNamespace(PE=lambda *args, **kwargs: pe, DIRECTORY_ENTRY={
            "IMAGE_DIRECTORY_ENTRY_IMPORT": 1, "IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT": 13})
        with patch.dict(sys.modules, pefile=module):
            with self.assertRaisesRegex(ValueError, "unexpected import"):
                bundle.check_pe(Path("test.exe"))
            pe.DIRECTORY_ENTRY_IMPORT = []
            pe.DIRECTORY_ENTRY_DELAY_IMPORT = [entry]
            bundle.check_pe(Path("test.exe"))

    def test_mac_inputs_omit_windows_locks(self):
        package_notices.build_inputs(self.root, windows=False)
        self.assertTrue((self.root / "inputs/ktech/exact-mips.patch").is_file())
        self.assertFalse((self.root / "inputs/ktech/windows-sources.lock.json").exists())

    def test_git_diff_with_multiple_files(self):
        diff = self.root / "sources.patch"
        chunks = []
        for name in ("alpha", "beta"):
            (self.root / name).write_bytes(b"old\n")
            chunks.append(f"diff --git a/{name} b/{name}\nindex 111..222 100644\n"
                          f"--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-old\n+new\n")
        diff.write_bytes("".join(chunks).encode())
        self.assertEqual(apply_patch.apply(self.root, diff), 2)
        for name in ("alpha", "beta"):
            self.assertEqual((self.root / name).read_bytes(), b"new\n")

    @unittest.skipUnless(os.name == "nt" or (sys.platform, platform.machine()) == ("darwin", "arm64"),
                         "requires a supported build platform")
    def test_preflight_codes_and_parent_traversal(self):
        (self.root / "child").mkdir()
        env = dict(os.environ, UV=str(self.root / "absent-uv"))
        for path, code in ((self.root / "child/../bad", 71), (self.root / "new", 72)):
            with self.subTest(path=path):
                if os.name == "nt":
                    args = ["pwsh", "-NoProfile", "-NonInteractive", "-File", PACKAGE / "build-windows.ps1",
                            "-Run", path, "-NativeRun", self.root, "-PreflightOnly"]
                else:
                    args = ["bash", PACKAGE / "build-macos.sh", path, "--preflight-only"]
                result = subprocess.run(args, env=env, capture_output=True, timeout=20)
                self.assertEqual(result.returncode, code, result.stderr)
        self.assertFalse((self.root / "bad").exists())
