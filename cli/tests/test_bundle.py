"""The frozen CLI may discover its own backend only. Source never guesses paths."""

import hashlib
import json
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox import __version__
from dst_toolbox.assets import backend
from dst_toolbox.errors import Problem
from windows_support import WINDOWS, make_directory_link


class Bundle(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.base / "backend"
        self.folder.mkdir()
        self.python = sys.executable
        self.enterContext(patch.object(sys, "executable", str(self.base / "dst-toolbox")))
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.manifest = self.base / "manifest.json"
        self.files = {}
        for name in ("ktech", "klei-scml-stage", "krane", "fullmoon-dst"):
            file = self.folder / (name + (".exe" if sys.platform == "win32" else ""))
            file.write_bytes(name.encode())
            file.chmod(0o755)
            self.files[file.relative_to(self.base).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
        self.manifest.write_text(json.dumps({"cli_version": __version__, "files": self.files}))

    def rejects(self, code, *args):
        with self.assertRaises(Problem) as caught:
            backend.resolve(*args)
        self.assertEqual((caught.exception.status, caught.exception.code), (2, code))

    def test_nested_tools_checked(self):
        directory = backend.resolve(None).parent
        self.assertEqual(directory, self.folder)
        for tool in ("klei-scml-stage", "krane", "fullmoon-dst", "ktech"):
            backend.resolve(directory, tool).write_bytes(b"changed")
            self.rejects("backend_integrity", directory, tool)
        self.rejects("backend_integrity", None)
        self.rejects("backend_integrity", directory / ".." / "backend")

    def test_override_and_source(self):
        self.rejects("backend_unavailable", self.base)
        self.rejects("backend_required", "")
        self.rejects("backend_required", "relative")
        self.manifest.unlink()
        external = self.base / "external"
        external.mkdir()
        file = external / Path(next(iter(self.files))).name
        file.write_bytes(b"custom")
        file.chmod(0o755)
        if WINDOWS:
            self.rejects("backend_unavailable", external)
            shutil.copyfile(self.python, file)
        self.assertEqual(backend.resolve(external), file)
        with patch.object(sys, "frozen", False):
            self.rejects("backend_required", None)

    def test_invalid_manifest(self):
        self.manifest.unlink()
        self.rejects("backend_integrity", None)
        for value in ("{", "[]", '{"cli_version":"outdated"}'):
            self.manifest.write_text(value)
            self.rejects("backend_integrity", None)

    def test_reject_alias(self):
        binary = backend.resolve(None)
        if WINDOWS:
            outside = self.base / "outside"
            self.folder.rename(outside)
            make_directory_link(self.folder, outside)
        else:
            copy = self.base / "outside"
            binary.rename(copy)
            binary.symlink_to(copy)
        self.rejects("backend_integrity", None)
