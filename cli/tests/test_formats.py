"""Run with unittest discovery. Exercise binary readers without starting a process per byte."""

from pathlib import Path
from struct import pack
import os
import sys
import tempfile
import unittest
from zipfile import ZIP_STORED, ZipInfo
import zlib

from samples import PAGE, anim, archive, build, complete, tex

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox.assets import examine
from dst_toolbox.errors import Problem


class Assets(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "data"

    def read(self, content, validate=True):
        self.path.write_bytes(content)
        return examine(self.path, details=not validate, validating=validate)

    def reject(self, content, code, status=1):
        with self.assertRaises(Problem) as raised:
            self.read(content)
        self.assertEqual((raised.exception.status, raised.exception.code), (status, code))

    def test_truncated_prefixes(self):
        for raw in [anim(), build(), tex(), complete()]:
            for i in range(4, len(raw)):
                with self.subTest(magic=raw[:4], length=i):
                    try:
                        data, warnings = self.read(raw[:i], validate=False)
                    except Problem as exc:
                        self.assertEqual(exc.status, 1)
                    else:
                        # Exactly at the optional string table boundary.
                        self.assertIn(data["kind"], ("anim", "build"))
                        self.assertIn("unresolved_names", warnings)

    def test_unknown_version(self):
        for magic, key in [(b"ANIM", "anim"), (b"BILD", "build")]:
            raw = magic + pack("<I", 99) + b"future data"
            data, warnings = self.read(raw, validate=False)
            self.assertEqual(data[key], {"version": 99})
            self.assertIn("unsupported_" + key + "_version", warnings)
            self.reject(raw, "unsupported_" + key + "_version", 2)
        self.reject(b"unknown", "unsupported_format", 2)

    def test_missing_names_preserve_id(self):
        data, warnings = self.read(anim(table=False), validate=False)
        self.assertIn("unresolved_names", warnings)
        action = data["anim"]["animations"][0]
        self.assertIsNone(action["bank"])
        self.assertEqual(action["bank_id"], 418580474)

    def test_header_counts_and_floats(self):
        a = anim()
        self.reject(a[:8] + bytes(4) + a[12:], "count_mismatch")
        self.reject(a[:12] + pack("<I", 0xffffffff) + a[16:], "truncated")
        self.reject(a[:37] + pack("<f", float("nan")) + a[41:], "non_finite")
        self.reject(a[:37] + bytes(4) + a[41:], "invalid_fps")
        self.reject(build() + b"x", "trailing_bytes")

    def test_intervals(self):
        for intervals, number in [(((0, 2),), 2), (((0, 1), (2, 1)), 1), (((2, 1),), 0)]:
            package = archive({"anim.bin": anim(number), "build.bin": build(intervals=intervals), PAGE: tex()})
            self.reject(package, "missing_frame")
        self.reject(build(intervals=((0, 2), (1, 1))), "overlapping_frames")
        self.reject(build(intervals=((0, 0),)), "invalid_duration")
        self.reject(build(intervals=((0xffffffff, 2),)), "invalid_duration")

    def test_vertices_and_pages(self):
        self.reject(build(start=1), "vertex_out_of_bounds")
        self.reject(build(page=1), "invalid_page")
        self.reject(build(page=0.5), "invalid_page")
        self.reject(build(filename="../tex"), "unsafe_path")
        self.reject(archive({"build.bin": build()}), "missing_texture", 2)
        data, warnings = self.read(build())
        self.assertIn("external_textures_unchecked", warnings)
        self.assertEqual(data["checks"], ["structure"])
        data, warnings = self.read(archive({"build.bin": build(), PAGE: tex()}))
        self.assertIn("texture_pages", data["checks"])
        self.assertFalse(warnings)

    def test_mips(self):
        for rgba, offset in [(False, 60), (True, 88)]:
            t = tex(rgba)
            data, _ = self.read(t)
            self.assertEqual([m["offset"] for m in data["ktex"]["mips"]], [28, offset])
            self.reject(t[:12] + bytes(2) + t[14:], "invalid_mip_layout")
            self.reject(t[:14] + bytes(4) + t[18:], "invalid_mip_layout")
            self.reject(t[:18] + pack("<H", 3) + t[20:], "invalid_mip_dimensions")
            self.reject(t + b"!", "trailing_bytes")
        self.reject(b"KTEX" + pack("<I", 0xFFFC4250), "unsupported_ktex_format", 2)

    def test_legacy_and_other_zip(self):
        for name, kind in [("build.xml", "legacy_xml"), ("other", "zip")]:
            raw = archive({name: b"not parsed"})
            self.assertEqual(self.read(raw, validate=False)[0]["kind"], kind)
            self.reject(raw, "unsupported_package", 2)

    def test_zip_integrity(self):
        raw = archive({"anim.bin": anim()}, ZIP_STORED)
        self.reject(raw.replace(b"idle", b"Idle"), "invalid_zip")
        self.reject(archive({"anim.bin": build()}), "wrong_magic")
        self.reject(archive({"build.bin": build(), PAGE: b"fake"}), "wrong_magic")
        self.reject(archive({str(i): b"" for i in range(513)}), "limit_exceeded", 2)

    def test_member_names(self):
        for path in ("../abc", "/x", "x//y", "C:abc", "dir\\x", "dir/AUX.foo", "COM1 ", "./x"):
            with self.subTest(path=path):
                raw = archive({path: b""})
                if path == "dir\\x" and os.name == "nt":
                    # zipfile.writestr normalizes backslashes on Windows; put the
                    # original member name back into both ZIP headers as raw bytes.
                    raw = raw.replace(b"dir/x", b"dir\\x")
                self.reject(raw, "unsafe_path")
        for x, y in [("x", "X"), ("e\u0301", "é"), ("d", "d/")]:
            self.reject(archive({x: b"", y: b""}), "duplicate_member")
        link = ZipInfo("alias")
        link.external_attr = 0o120777 << 16
        self.reject(archive({link: b"other"}), "unsafe_member")

    def test_zip_unicode_alias(self):
        for alias in (b"../escape", b"build.bin", b""):
            info = ZipInfo("other")
            info.extra = pack("<HHBI", 0x7075, 5 + len(alias), 1, zlib.crc32(b"other")) + alias
            self.reject(archive({"build.bin": build(), PAGE: tex(), info: build()}), "invalid_zip")

    def test_name_table_and_empty_build(self):
        self.reject(build().replace(b"blade", b"other"), "name_id_mismatch")
        self.reject(b"BILD" + pack("<3I", 6, 0, 0) + bytes(16), "missing_atlas_table")

    def test_zip64_invalid_offset(self):
        info = ZipInfo("extra")
        info.extra = pack("<HHQ", 1, 8, 2**64-1)
        raw = archive({"build.bin": build(), PAGE: tex(), info: b"data"})
        pos = raw.rfind(b"PK\x01\x02") + 42
        self.reject(raw[:pos] + b"\xff"*4 + raw[pos+4:], "invalid_zip")

    def test_smaller_declared_size(self):
        for method in (ZIP_STORED, 8):
            raw = archive({"build.bin": build(), PAGE: tex() + b"!"}, method)
            pos = raw.rfind(b"PK\x01\x02")
            raw = raw[:pos+16] + pack("<I", zlib.crc32(tex())) + raw[pos+20:]
            raw = raw[:pos+24] + pack("<I", len(tex())) + raw[pos+28:]
            self.reject(raw, "invalid_zip")
