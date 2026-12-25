"""Offline checks for the source subset used by the sampler and its source archive."""

import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCML = Path(__file__).resolve().parents[1] / "native/scml"
spec = importlib.util.spec_from_file_location("scml_fetch", SCML / "fetch.py")
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)


class ScmlSource(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.inputs = self.root / "original"
        self.inputs.mkdir()
        self.files = {"LICENSE": b"unchanged"}
        self.expected = dict(self.files)
        for suffix, removed in [("cpp", set(range(5, 35)) - {33}), ("h", set(range(28, 32)))]:
            name = "src/app/scml/XML_Helpers." + suffix
            lines = [f"example {line}\n".encode() for line in range(1, 41)]
            self.files[name] = b"".join(lines)
            self.expected[name] = b"".join(
                b"\n" if i in removed else line for i, line in enumerate(lines, 1)
            )
        blobs = {}
        original, filtered = [], []
        for name, data in self.files.items():
            path = self.inputs / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            blobs[name] = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            original.append(f"{hashlib.sha256(data).hexdigest()}  upstream/{name}\n")
            if data != self.expected[name]:
                filtered.append(f"{hashlib.sha256(self.expected[name]).hexdigest()}  upstream/{name}\n")
        (self.root / "upstream.lock.json").write_text(json.dumps({"blobs": blobs, "commit": "fixture"}))
        (self.root / "upstream.sha256").write_text("".join(original))
        (self.root / "filtered.sha256").write_text("".join(filtered))
        self.enterContext(patch.object(fetch, "ROOT", self.root))
        self.enterContext(patch.object(fetch.urllib.request, "urlopen", side_effect=AssertionError))

    def test_filtered_source_replays_without_old_branch_or_unlisted_files(self):
        (self.inputs / "unlisted.txt").write_text("ignore")
        source = self.inputs
        for stage in ("corresponding", "build"):
            target = self.root / stage
            fetch.fetch(target, source)
            fetch.verify_filtered(target)
            self.assertFalse((target / "unlisted.txt").exists())
            for name, expected in self.expected.items():
                self.assertEqual((target / name).read_bytes(), expected)
                self.assertEqual((self.inputs / name).read_bytes(), self.files[name])
            source = target

    def test_download_and_source_archive_prepare_identical_inputs(self):
        def sample(url):
            return self.files[url.split("/fixture/")[1]]

        with patch.object(fetch, "download", side_effect=sample):
            fetch.fetch(self.root / "download")
        fetch.verify_filtered(self.root / "download")
        for name, expected in self.expected.items():
            self.assertEqual((self.root / "download" / name).read_bytes(), expected)

    def test_original_lock_rejects_change_even_within_excluded_lines(self):
        path = self.inputs / "src/app/scml/XML_Helpers.cpp"
        path.write_bytes(path.read_bytes().replace(b"example 5", b"changed 5"))
        with self.assertRaisesRegex(ValueError, "XML_Helpers"):
            fetch.fetch(self.root / "build", self.inputs)

    def test_direct_build_requires_clean_locked_inputs(self):
        with self.assertRaisesRegex(ValueError, "XML_Helpers"):
            fetch.verify_filtered(self.inputs)
        target = self.root / "build"
        fetch.fetch(target, self.inputs)
        (target / "LICENSE").write_text("changed")
        with self.assertRaisesRegex(ValueError, "LICENSE"):
            fetch.verify_filtered(target)

    def test_missing_filter_lock_cannot_restore_original_source(self):
        unchanged = [row for row in (self.root / "upstream.sha256").read_text().splitlines()
                     if "XML_Helpers" in row]
        for replacement in ("", "\n".join(unchanged)):
            (self.root / "filtered.sha256").write_text(replacement)
            with self.assertRaises(ValueError):
                fetch.fetch(self.root / "build", self.inputs)
