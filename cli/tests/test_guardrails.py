"""Cross-platform controls for path, process and handoff diagnostics."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI / "scripts/package"))
import handoff
from dst_toolbox.assets import backend, files
from dst_toolbox.errors import Problem


class Guardrails(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_windows_parent_components_are_checked_before_io(self):
        path = self.root / "missing" / ".." / "child"
        source = self.root / "source"
        source.write_bytes(b"test")
        with patch.object(sys, "platform", "win32"):
            self.assertTrue(files.is_link(path))
            with self.assertRaises(Problem) as error:
                files.read_bytes(path)
            self.assertEqual(error.exception.code, "unsafe_path")
            with self.assertRaises(Problem), files.staging(path):
                self.fail("unexpected staging")
            with self.assertRaises(Problem) as error:
                files.publish(source, path)
            self.assertEqual(error.exception.code, "output_unavailable")
        self.assertTrue(source.exists())
        self.assertFalse((self.root / "child").exists())

    def test_windows_executable_headers(self):
        tool = self.root / "ktech.exe"
        header = bytearray(512)
        header[:2] = b"MZ"
        header[60:64] = (128).to_bytes(4, "little")
        header[128:134] = b"PE\0\0\x64\x86"
        header[148:154] = b"\xf0\0\x02\0\x0b\x02"
        tool.write_bytes(header)
        self.assertTrue(backend._windows_executable(tool))
        for offset in (0, 60, 128, 132, 150, 152):
            with self.subTest(offset=offset):
                bad = header.copy()
                bad[offset] ^= 1 if offset != 150 else 2
                tool.write_bytes(bad)
                self.assertFalse(backend._windows_executable(tool))
        for truncated in (b"", b"MZ", header[:154]):
            tool.write_bytes(truncated)
            self.assertFalse(backend._windows_executable(tool))

    def test_local_launch_errors_do_not_advance_task(self):
        for code in ("backend_job_unavailable", "backend_unavailable"):
            work = self.root / code
            work.mkdir()
            with patch.object(backend, "invoke", side_effect=Problem(code, "local")):
                with self.assertRaisesRegex(handoff.Failure, code):
                    handoff.build(work, CLI, "windows")
            self.assertNotIn(code, handoff.RUN_FAILURES)

    def test_invalid_task_types_are_explicit(self):
        for task in ({}, {"phase": []}, {"phase": "waiting_windows", "revision": None,
                                       "tree": 2, "schema": 1, "mac": {}}):
            with self.assertRaisesRegex(handoff.Failure, "invalid_task"):
                handoff.validate_task(task, {})
        with patch.object(handoff, "read_files", return_value={}):
            with self.assertRaisesRegex(handoff.Failure, "invalid_task"):
                handoff.load("a" * 40)

    def test_replacement_requires_exact_head_even_when_task_unreadable(self):
        from argparse import Namespace
        revision, head = "b"*40, "a"*40
        args = Namespace(action="mac", work=self.root, completed=None, revision=None, replace="c"*40)
        self.enterContext(patch.object(handoff, "fetch", return_value=(revision, head)))
        self.enterContext(patch.object(handoff.platform, "system", return_value="Darwin"))
        self.enterContext(patch.object(handoff.platform, "machine", return_value="arm64"))
        self.enterContext(patch.object(handoff, "load", side_effect=handoff.Failure("invalid_task")))
        self.enterContext(patch.object(handoff, "git", return_value=b"e"*40))
        prepare = self.enterContext(patch.object(handoff, "prepare", side_effect=handoff.Failure("stop")))
        for token, code in ((None, "invalid_task"), ("c"*40, "task_active"), (head, "stop")):
            args.replace = token
            with self.assertRaisesRegex(handoff.Failure, code):
                handoff.execute(args)
        prepare.assert_called_once()

    def test_invalid_selftest_output_after_launch_is_reportable(self):
        data = handoff.data
        with patch.object(data, "runtime", return_value=(Path("tool"), {})):
            for out in (b"invalid\n", b"{}\n", b'{"passed":true,"command":"selftest","code":"ok","report_version":1}\n'):
                result = subprocess.CompletedProcess([], 0, out, b"")
                with patch.object(subprocess, "run", return_value=result):
                    with self.assertRaisesRegex(data.Failure, "invalid_selftest"):
                        data.run(self.root, "windows")
        self.assertIn("invalid_selftest", handoff.RUN_FAILURES)
        self.assertNotIn("invalid_json", handoff.RUN_FAILURES)
