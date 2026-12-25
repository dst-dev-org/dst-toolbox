"""Preview notices must trace the selected target and preserve upstream texts."""

import hashlib
from io import BytesIO
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/package"))
import package_notices as notices


class Notices(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "licenses"
        self.output.mkdir()

    def crate(self, name, texts):
        path = self.root / "cache" / "index" / f"{name}-1.0.0.crate"
        path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(path, "w:gz") as tar:
            for label, content in texts.items():
                entry = tarfile.TarInfo(f"{name}-1.0.0/{label}")
                entry.size = len(content)
                tar.addfile(entry, BytesIO(content))
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_target_build_closure_and_shared_notices(self):
        texts = {"LICENSE": b"same", "NOTICE": b"note", "src/file.rs": b"skip"}
        lock = {(name, "1.0.0"): self.crate(name, texts) for name in ("first", "second", "unused")}
        tree = "fullmoon-dst v0.4.0 (local)|AGPL-3.0-or-later\nfirst v1.0.0|MIT\n"
        tree += "second v1.0.0 (proc-macro)|MIT\nfirst v1.0.0|MIT\n"
        rows = notices.crate_records(tree, lock, self.root / "cache", self.output)
        self.assertEqual([row["name"] for row in rows], ["first", "second"])
        for row in rows:
            self.assertEqual(row["sha256"], lock[row["name"], "1.0.0"])
            self.assertEqual([(self.output / f).read_bytes() for f in row["texts"]], [b"same", b"note"])
        self.assertNotEqual(rows[0]["texts"], rows[1]["texts"])

    def test_crate_checksum_and_missing_license(self):
        checksum = self.crate("sample", {"src/lib.rs": b"fn main() {}"})
        for wanted in ("0" * 64, checksum):
            with self.subTest(checksum=wanted), self.assertRaises(ValueError):
                notices.crate_records("sample v1.0.0|MIT", {("sample", "1.0.0"): wanted},
                                      self.root / "cache", self.output)

    def test_wheel_texts(self):
        with patch.object(notices.metadata, "distribution") as dist:
            paths = ["a.dist-info/licenses/LICENSE", "a.dist-info/licenses/sub/COPYRIGHT",
                     "a.dist-info/METADATA"]
            for name in paths:
                path = self.root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
            dist.return_value.files = paths
            dist.return_value.locate_file.side_effect = self.root.joinpath
            names = notices.wheel_notices("a", self.output)
            self.assertEqual([(self.output / p).read_text() for p in names], paths[:2])

    def test_official_texts_are_verified_per_platform(self):
        mac = notices.upstream_notices(self.output, False)
        self.assertEqual(set(mac), {"MPL-2.0.txt", "GPL-3.0.txt", "SCMLpp-MIT.txt",
                                    "CPython-incorporated.txt", "COPYRIGHT-library.html"})
        self.assertIn(b"Unicode Character Database", (self.output / "CPython-incorporated.txt").read_bytes())
        windows = notices.upstream_notices(self.output, True)
        self.assertEqual(set(windows) - set(mac),
                         {"GCC-Runtime-3.1.txt", "winpthreads.txt", "MinGW-w64.txt", "MinGW-runtime.txt"})
        for name, source in windows.items():
            self.assertEqual(hashlib.sha256((self.output / name).read_bytes()).hexdigest(),
                             source["sha256"])
        (self.output / "MPL-2.0.txt").write_bytes(b"tampered")
        with patch.object(notices, "CLI", self.root), self.assertRaises(ValueError):
            notices.upstream_notices(self.output, False)

    def test_locked_build_inputs(self):
        notices.build_inputs(self.output, windows=True)
        for name in ("scml/upstream.lock.json", "scml/filtered.sha256", "package/python-sources.lock.json",
                     "ktech/exact-mips.patch", "ktech/low-alpha.patch",
                     "ktech/windows-sources.lock.json", "package/requirements-windows.txt"):
            self.assertTrue((self.output / "inputs" / name).is_file(), name)
        self.assertFalse((self.output / "inputs/package/requirements-macos.txt").exists())
