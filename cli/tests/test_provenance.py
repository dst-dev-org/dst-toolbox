"""Release materials must be pinned, platform-specific and checked after unpacking."""

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/package"))
import handoff
import package_notices as notices
import python_source


class Provenance(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_mismatched_archive_not_extracted(self):
        bad = self.root / "bad.tar.gz"
        bad.write_bytes(b"not the selected release")
        with self.assertRaisesRegex(ValueError, "checksum"):
            python_source.unpack(bad, self.root, python_source.locked(False))
        self.assertFalse((self.root / "python").exists())

    def test_explicit_archive_cannot_fall_back_to_network(self):
        with patch.dict("os.environ", DST_PYTHON_ARCHIVE=str(self.root / "missing")), \
                patch("urllib.request.urlopen") as network:
            with self.assertRaises(FileNotFoundError):
                python_source.prepare(self.root, True)
            network.assert_not_called()

    def test_pinned_interpreter_uses_its_build_tree(self):
        for windows in (True, False):
            record = python_source.locked(windows)
            self.assertIn(record["version"], record["url"])
            self.assertIn("windows" if windows else "darwin", record["url"])
            with self.assertRaisesRegex(ValueError, "interpreter"):
                python_source.check_interpreter(self.root, windows)

    def test_notices_and_provenance_compared_against_checkout(self):
        for win in (False, True):
            dest = self.root / str(win)
            dest.mkdir()
            report = notices.upstream_notices(dest, win)
            meta = notices.source_metadata(win)
            self.assertEqual("zlib.tar.gz" in meta["native_sources"], win)
            self.assertEqual(meta["python"], python_source.locked(win)["version"])
            notices.verify_inputs(dest, report, meta, win)
            for field in ("sampler", "native_sources", "python", "python_source"):
                with self.assertRaisesRegex(ValueError, field):
                    notices.verify_inputs(dest, report, dict(meta, **{field: None}), win)
            # Rewriting an accompanying manifest must not bless an altered notice.
            (dest / "SCMLpp-MIT.txt").write_bytes(b"other")
            report["SCMLpp-MIT.txt"]["sha256"] = hashlib.sha256(b"other").hexdigest()
            with self.assertRaisesRegex(ValueError, "notice"):
                notices.verify_inputs(dest, report, meta, win)

    def test_changed_embedded_lock_fails(self):
        notices.build_inputs(self.root, False)
        (self.root / "inputs/scml/filtered.sha256").write_text("modified")
        with self.assertRaisesRegex(ValueError, "filtered.sha256"):
            notices.verify_copies(self.root, False)

    def test_component_texts_are_required(self):
        for files in ([], ["../NOTICE"], ["/LICENSE"], ["not-present"]):
            with self.subTest(files=files), self.assertRaises(ValueError):
                notices.check_texts(self.root, files)
        (self.root / "license").write_bytes(b"grant")
        notices.check_texts(self.root, ["license"])

    def test_vc_preflight_is_local(self):
        with patch.object(handoff.backend, "invoke", return_value=76):
            with self.assertRaisesRegex(handoff.Failure, "preflight_vc_failed"):
                handoff.build(self.root, self.root, "windows")
        self.assertNotIn("preflight_vc_failed", handoff.RUN_FAILURES)

    def test_rust_inventory_cannot_be_empty(self):
        with self.assertRaisesRegex(ValueError, "Rust"):
            notices.verify_components(self.root, {"rust": {}}, False)
