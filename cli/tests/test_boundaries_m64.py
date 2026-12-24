"""M6.4 process, path, report and direction regressions."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_scml import EXAMPLES, NATIVE
from test_texture import ConversionCase
from windows_support import make_directory_link

sys.path.insert(0, str(EXAMPLES.parent / "src"))
from dst_toolbox.assets import backend, files
from dst_toolbox.errors import Problem


class Boundaries(ConversionCase):
    def test_linked_ancestor(self):
        real = self.cwd / "real"
        (real / "inner").mkdir(parents=True)
        (real / "inner/input").write_bytes(b"x")
        alias = self.cwd / "alias"
        make_directory_link(alias, real)
        with self.assertRaises(Problem):
            files.read_bytes(alias / "inner/input")
        with self.assertRaises(Problem), files.staging(alias / "inner/output"):
            self.fail("accepted redirected output")
        self.assertTrue(files.is_link(alias / "missing/child"))
        self.assertFalse(files.is_link(real / "inner/input/child"))
        if sys.platform == "darwin":
            for base in ("/var", "/tmp"):
                self.assertFalse(files.is_link(Path(base) / "missing/child"))

    @unittest.skipUnless(os.name == "posix", "POSIX process groups")
    def test_cleanup_preserves_timeout_and_interrupt(self):
        with patch.object(subprocess, "Popen") as spawn, patch.object(os, "killpg", side_effect=PermissionError):
            child = spawn.return_value.__enter__.return_value
            child.wait.side_effect = subprocess.TimeoutExpired("stub", 1)
            with self.assertRaises(Problem) as error:
                backend.invoke(Path("stub"), self.cwd, [], 1)
            self.assertEqual(error.exception.code, "backend_timeout")
            child.wait.side_effect = KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                backend.invoke(Path("stub"), self.cwd, [], 1)

    def test_native_environment(self):
        with patch.dict(os.environ, {"DYLD_LIBRARY_PATH": "external", "LD_PRELOAD": "external"}):
            env = backend._environment(self.cwd)
        self.assertNotIn("DYLD_LIBRARY_PATH", env)
        self.assertNotIn("LD_PRELOAD", env)

    def test_required_position(self):
        error = self.call("assets", "inspect", status=2)
        self.assertEqual(error["data"]["required"], ["FILE"])

    @unittest.skipUnless(NATIVE, "requires native backends")
    def test_reference_duplicate(self):
        (self.cwd / "report.json").write_bytes(b'{"schema":1,"schema":1}')
        self.assertEqual(self.call("selftest", "--compare", ".", status=1)["code"], "invalid_reference")

    @unittest.skipUnless(NATIVE, "requires native backends")
    def test_scml_direction_collision(self):
        shutil.copytree(EXAMPLES / "animation", self.cwd / "src")
        path = self.cwd / "src/crystal.json"
        doc = json.loads(path.read_bytes())
        a, b = doc["animations"]
        a.update(name="Idle_up", fps=40)
        b.update(name="idle", fps=40, facing="up", frames=a["frames"])
        path.write_text(json.dumps(doc), encoding="utf-8")
        result = self.call("assets", "anim", "pack", path, "--out", "a.zip")
        self.assertIn("duplicate_animation", result["warnings"])
        error = self.call("assets", "anim", "unpack", "a.zip", "--out", "edit", status=1)
        self.assertEqual(error["code"], "duplicate_animation")
        self.assertFalse((self.cwd / "edit").exists())

    @unittest.skipUnless(NATIVE, "requires native backends")
    def test_scml_case_collision_before_sampling(self):
        from copy import deepcopy
        from xml.etree import ElementTree
        shutil.copytree(EXAMPLES / "scml", self.cwd / "src")
        path = self.cwd / "src/demo.scml"
        tree = ElementTree.parse(path)
        entity = tree.find("entity")
        clip = deepcopy(entity.find("animation"))
        clip.set("id", "99")
        clip.set("name", clip.get("name").upper())
        entity.append(clip)
        tree.write(path)
        result = self.call("assets", "anim", "pack", path, "--out", "bad.zip", status=1)
        self.assertEqual(result["code"], "duplicate_animation")
