"""Native reuse must be tied to the same inputs as a clean Windows package."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/package"))
import native_receipt as receipt


class NativeReceipt(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.old = self.root / "build"
        self.new = self.root / "new run, 2"
        self.new.mkdir()
        self.identity = self.enterContext(patch.object(receipt, "identity", return_value=("a"*40, "b"*40)))
        for name in receipt.FILES:
            file = self.old / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_bytes(name.encode())

    def test_reuse_only_verified_inputs(self):
        (self.old / "backend/fullmoon-dst.exe").touch()
        receipt.record(self.old, receipt.source_id())
        receipt.reuse(self.old, self.new)
        self.assertFalse((self.new / "backend/fullmoon-dst.exe").exists())
        for name in receipt.FILES:
            self.assertEqual((self.new / name).read_bytes(), name.encode())
        self.assertFalse((self.new / "src").samefile(self.old / "src"))

    def test_changed_checkout_cannot_issue_receipt(self):
        started = receipt.source_id()
        self.identity.return_value = ("c"*40, "d"*40)
        with self.assertRaisesRegex(ValueError, "changed"):
            receipt.record(self.old, started)
        self.assertFalse((self.old / receipt.RECEIPT).exists())

    def test_missing_or_stale_receipt(self):
        with self.assertRaises(FileNotFoundError):
            receipt.reuse(self.old, self.new)
        receipt.record(self.old, receipt.source_id())
        for identity in (("c"*40, "b"*40), ("a"*40, "c"*40), (None, None)):
            self.identity.return_value = identity
            with self.assertRaises(ValueError):
                receipt.reuse(self.old, self.new)
        self.assertFalse(list(self.new.iterdir()))

    def test_native_and_notice_mismatch(self):
        receipt.record(self.old, receipt.source_id())
        for name in ("backend/krane.exe", "src/zlib/LICENSE", "sampler/upstream/LICENSE",
                     "src/ktools/test/src/minimap_atlas.tex"):
            file = self.old / name
            file.write_bytes(b"changed")
            with self.subTest(name=name), self.assertRaises(ValueError):
                receipt.reuse(self.old, self.new)
            file.write_bytes(name.encode())
        self.assertFalse(list(self.new.iterdir()))
