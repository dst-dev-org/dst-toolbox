"""Windows-specific path and process-lifecycle checks, kept separate from the M1-M5 suite."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dst_toolbox.assets import backend, files
from dst_toolbox.assets.atlas import manifest as atlas_manifest
from dst_toolbox.errors import Problem
from windows_support import WINDOWS, install_stub, make_directory_link, stub_env


def process_running(pid):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER -> already gone
    try:
        return kernel32.WaitForSingleObject(handle, 0) != 0  # nonzero WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


@unittest.skipUnless(WINDOWS, "Windows-specific path tests")
class WindowsLinks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="Windows 专测 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.actual = self.root / "actual"
        self.actual.mkdir()
        (self.actual / "keep.bin").write_bytes(b"payload")
        self.link = self.root / "linked"
        make_directory_link(self.link, self.actual)

    def test_junction_is_rejected_as_input_and_output_parent(self):
        self.assertTrue(self.link.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        self.assertTrue(files.is_link(self.link))
        with self.assertRaises(Problem) as caught:
            atlas_manifest.sources(self.link)
        self.assertEqual(caught.exception.code, "unsafe_path")
        with self.assertRaises(Problem) as caught:
            with files.staging(self.link / "new.tex"):
                pass
        self.assertEqual(caught.exception.code, "output_unavailable")
        self.assertFalse((self.actual / "new.tex").exists())

    def test_parent_components_before_junction(self):
        parent = self.root / "missing" / ".." / self.link.name
        with self.assertRaises(Problem) as caught:
            files.read_bytes(parent / "keep.bin")
        self.assertEqual(caught.exception.code, "unsafe_path")
        with self.assertRaises(Problem), files.staging(parent / "new.tex"):
            self.fail("unexpected staging")
        self.assertFalse((self.actual / "new.tex").exists())

    def test_nested_junction_child_is_rejected(self):
        (self.root / "source").mkdir()
        (self.root / "source" / "real.png").write_bytes(b"not even read")
        make_directory_link(self.root / "source" / "nested", self.actual)
        with self.assertRaises(Problem) as caught:
            atlas_manifest.sources(self.root / "source")
        self.assertEqual(caught.exception.code, "unsafe_path")


@unittest.skipUnless(WINDOWS, "Windows process-lifecycle tests")
class WindowsProcesses(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="Windows 进程 测试 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fake = self.root / "fake"
        install_stub(self.fake, "ktech", self)
        self.exe = self.fake / "ktech.exe"
        self.parent_pid = self.root / "parent.pid"
        self.child_pid = self.root / "child.pid"

    def test_doctor_checks_external_format_without_running_it(self):
        from dst_toolbox.cli import requirements
        self.assertEqual(requirements("assets.tex.pack", self.fake), self.exe)
        self.exe.write_bytes(b"not a PE")
        with self.assertRaises(Problem) as caught:
            requirements("assets.tex.pack", self.fake)
        self.assertEqual(caught.exception.code, "backend_unavailable")

    def environment(self, mode):
        return stub_env(
            mode,
            DST_FAKE_PARENT_PID=self.parent_pid,
            DST_FAKE_CHILD_PID=self.child_pid,
        )

    def wait_dead(self, pid, seconds=8):
        for _ in range(seconds * 10):
            if not process_running(pid):
                return True
            import time
            time.sleep(0.1)
        return False

    def test_reject_unmanaged_process_before_resume(self):
        with patch.object(backend, "_windows_job", return_value=None), \
                patch.object(backend, "_resume_windows") as resume:
            with self.assertRaises(Problem) as caught:
                backend.invoke(self.exe, self.root, [], 1)
        self.assertEqual((caught.exception.status, caught.exception.code), (2, "backend_job_unavailable"))
        resume.assert_not_called()

    def test_timeout_reaps_parent_and_child(self):
        with patch.dict(os.environ, self.environment("spawn_child_sleep")):
            with self.assertRaises(Problem) as caught:
                backend.invoke(self.exe, self.root, [], 1)
        self.assertEqual((caught.exception.status, caught.exception.code), (2, "backend_timeout"))
        parent = int(self.parent_pid.read_text().strip())
        child = int(self.child_pid.read_text().strip())
        self.assertNotEqual(parent, child)
        self.assertTrue(self.wait_dead(parent), "timed-out backend parent is alive")
        self.assertTrue(self.wait_dead(child), "timed-out backend descendant is alive")

    def test_normal_exit_closes_job_and_reaps_leftover_child(self):
        with patch.dict(os.environ, self.environment("spawn_child_exit")):
            status = backend.invoke(self.exe, self.root, [], 5)
        self.assertEqual(status, 0)
        child = int(self.child_pid.read_text().strip())
        self.assertTrue(self.wait_dead(child), "leftover backend descendant is alive")


if __name__ == "__main__":
    unittest.main()
