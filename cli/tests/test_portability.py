"""Filesystem and child-process contracts shared by both native builds."""

import errno
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_texture import BACKEND, ConversionCase
from windows_support import tool_name

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI / "src"))
sys.path.insert(0, str(CLI / "scripts/package"))
from dst_toolbox.assets import backend, files
from dst_toolbox.errors import Problem
import apply_patch


class NativePatch(ConversionCase):
    def setUp(self):
        super().setUp()
        self.target = self.cwd / "sample"
        self.patch = self.cwd / "change.patch"

    def change(self, body):
        self.patch.write_bytes(b"--- a/sample\n+++ b/sample\n" + body)
        apply_patch.apply(self.cwd, self.patch)

    def test_context_and_eol(self):
        self.target.write_bytes(b"before\r\nold\r\n")
        self.change(b"@@ -2 +2 @@\n-old\n+new\n")
        self.assertEqual(self.target.read_bytes(), b"before\r\nnew\r\n")

    def test_refuse_malformed_counts_and_ambiguous_context(self):
        for original, header in (
            (b"old\n", b"@@ -1,2 +1 @@"),
            (b"old\n", b"@@ -1 +1,2 @@"),
            (b"old\nold\n", b"@@ -1 +1 @@"),
        ):
            with self.subTest(header=header), self.assertRaises(SystemExit):
                self.target.write_bytes(original)
                self.change(header + b"\n-old\n+new\n")
            self.assertEqual(self.target.read_bytes(), original)

    @unittest.skipUnless(BACKEND, "requires native sampler")
    def test_stage_in_unicode_directory(self):
        shutil.copytree(CLI / "examples/scml", self.cwd / "input")
        stage = self.cwd / "stage"
        stage.mkdir()
        command = [Path(BACKEND) / tool_name("klei-scml-stage"),
                   "--input", "input/demo.scml", "--stage", "stage"]
        subprocess.run(command, cwd=self.cwd, capture_output=True, check=True, timeout=10)
        original = {p.name: p.read_bytes() for p in stage.iterdir()}
        self.assertEqual(set(original), {"images.lst", "build.xml", "animation.xml"})
        result = subprocess.run(command, cwd=self.cwd, capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in stage.iterdir()}, original)


class Filesystem(ConversionCase):
    def test_unreadable_link_metadata(self):
        with patch.object(Path, "lstat", side_effect=PermissionError):
            self.assertTrue(files.is_link(self.cwd))
        self.assertFalse(files.is_link(self.cwd / "absent"))

    @unittest.skipUnless(sys.platform == "darwin", "macOS system temp alias")
    def test_system_tmp_only(self):
        self.assertFalse(files.is_link(Path("/tmp")))
        alias = self.cwd / "tmp"
        alias.symlink_to("/private/tmp")
        self.assertTrue(files.is_link(alias))

    @unittest.skipIf(os.name == "nt", "file symlink permission required")
    def test_inspect_validate_links(self):
        (self.cwd / "data").write_bytes(b"demo")
        (self.cwd / "alias").symlink_to("data")
        for op in ("inspect", "validate"):
            self.assertEqual(self.call("assets", op, "alias", status=1)["code"], "unsafe_path")

    def test_existing_target_wins(self):
        src, dst = self.cwd / "src", self.cwd / "dst"
        src.write_bytes(b"new")
        dst.write_bytes(b"original")
        with self.assertRaises(Problem) as caught:
            files.publish(src, dst)
        self.assertEqual(caught.exception.code, "output_exists")
        self.assertEqual(dst.read_bytes(), b"original")

    def test_failed_publication_is_output_error(self):
        src, dst = self.cwd / "src", self.cwd / "dst"
        src.write_bytes(b"new")
        with patch.object(files, "rename_new", side_effect=OSError(errno.EACCES, "denied")):
            with self.assertRaises(Problem) as caught:
                files.publish(src, dst)
        self.assertEqual(caught.exception.code, "output_unavailable")
        self.assertFalse(dst.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX native rename")
    def test_no_overwriting_fallback(self):
        with patch.object(files.ctypes, "CDLL", return_value=object()):
            with self.assertRaises(Problem) as caught:
                files.rename_new(self.cwd / "src", self.cwd / "dst")
        self.assertEqual(caught.exception.code, "exclusive_rename_unavailable")


class Processes(ConversionCase):
    @unittest.skipUnless(os.name == "posix", "POSIX child process groups")
    def test_interrupt_terminates_group(self):
        with patch.object(subprocess, "Popen") as spawn, patch.object(os, "killpg") as kill:
            process = spawn.return_value.__enter__.return_value
            process.wait.side_effect = KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                backend.invoke(Path("ktech"), self.cwd, [], 1)
            self.assertTrue(spawn.call_args.kwargs["start_new_session"])
            kill.assert_called_once_with(process.pid, signal.SIGKILL)

    def test_magick_settings_are_private(self):
        env = {"MAGICK_CONFIGURE_PATH": "external", "MAGICK_TEMPORARY_PATH": "external"}
        with patch.dict(os.environ, env):
            with patch.object(subprocess, "Popen", side_effect=OSError) as spawn:
                with self.assertRaises(Problem) as error:
                    backend.invoke(Path("ktech"), self.cwd, [], 1)
                self.assertEqual((error.exception.status, error.exception.code), (2, "backend_unavailable"))
            child = spawn.call_args.kwargs["env"]
            self.assertNotIn("MAGICK_CONFIGURE_PATH", child)
            self.assertEqual(Path(child["MAGICK_TEMPORARY_PATH"]), self.cwd)
            self.assertEqual(os.environ["MAGICK_TEMPORARY_PATH"], "external")
