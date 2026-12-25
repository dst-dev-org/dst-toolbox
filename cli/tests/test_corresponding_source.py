"""The source archive must describe the built tree, not a developer cache."""
import hashlib
from io import BytesIO
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/package"))
import corresponding_source as cs


class CorrespondingSource(unittest.TestCase):
    def test_omit_assets_and_bootloaders(self):
        files = ("src/ok.cpp", "LICENSE", "lib/squish/libSquish.png", "lib/squish/libSquish.svg",
                 "test/src/chester/anim.bin", "test/src/minimap_data.xml", "test/src/foo.tex",
                 "vcruntime140.dll", "extra.exe", "wheel.whl", "lib.a")
        buffer = BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for name in files:
                info = tarfile.TarInfo("ktools/" + name)
                info.size = 4
                tar.addfile(info, BytesIO(b"data"))
        result = cs.source_tar(buffer.getvalue())
        with tarfile.open(fileobj=BytesIO(result)) as tar:
            self.assertEqual(tar.getnames(), ["ktools/src/ok.cpp", "ktools/LICENSE"])
        self.assertFalse(cs.include("PyInstaller/bootloader/Darwin-64bit/run"))
        self.assertTrue(cs.include("bootloader/src/pyi_main.c"))

    def test_git_tree_checks_exported_bytes_and_modes(self):
        oid = "0" * 40
        blob = hashlib.sha1(b"blob 2\0ok").hexdigest()
        for mode, content in ((cs.REGULAR, b"ok"), (cs.EXECUTABLE, b"ok"), (cs.REGULAR, b"no")):
            buf = BytesIO()
            with ZipFile(buf, "w") as z:
                z.comment = oid.encode()
                cs.add(z, "test", content, mode)
            outputs = (b"", f"{oid}\n{oid}".encode(),
                       f"100644 blob {blob}\ttest\0".encode(), buf.getvalue())
            with patch.object(cs, "git", side_effect=outputs):
                if mode == cs.REGULAR and content == b"ok":
                    self.assertEqual(cs.project()[1], {"project/test": (mode, b"ok")})
                else:
                    with self.assertRaises(ValueError):
                        cs.project()

    def test_filtered_lock_overrides_original(self):
        lock, digests = cs.dependencies()
        self.assertTrue({"native/ktools.tar", "native/ImageMagick.tar"}.issubset(lock))
        for line in (cs.SCML / "filtered.sha256").read_text().splitlines():
            digest, name = line.split("  ")
            self.assertEqual(digests["scml/" + name], digest)

    def test_windows_libffi_follows_checkout_not_branch_head(self):
        rev = "16fad4855b3d8c03b5910e405ff3a04395b39a98"
        recipe = f'def build_libffi():\n    run(["checkout", "{rev}"])\n'
        notice = (cs.REPO / "cli/licenses/runtime-libffi-windows.txt").read_bytes()
        self.assertIn(b"1996-2021", notice)
        self.assertIn(f"python/cpython-source-deps-libffi-{rev}.tar", cs.dependencies()[0])
        cs.check_libffi(recipe, notice)
        for changed in (recipe.replace(rev, "0" * 40), 'def build_libffi(): pass',
                        'def build_libffi(): pass\ndef other():\n' + recipe.split("\n", 1)[1]):
            with self.assertRaisesRegex(ValueError, "libffi"):
                cs.check_libffi(changed, notice)
        with self.assertRaisesRegex(ValueError, "libffi"):
            cs.check_libffi(recipe, b"unrelated notice")

    def test_invalid_source_paths(self):
        for name in ("x/../file", "x//file", "x\\file", "/file", "C:/file", ".git/file"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                cs.check_path(name)

    def test_changed_payload_and_extra_file_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for i, files in enumerate(({"a": b"bad"}, {"a": b"ok", "log": b"private"}, {})):
                path = root / f"{i}.zip"
                with ZipFile(path, "w") as z:
                    for name, data in files.items():
                        cs.add(z, name, data)
                with ZipFile(path) as z, self.assertRaises(ValueError):
                    cs.verify_members(z, {"a": (0o100644, cs.sha(b"ok"))})

    def test_wrong_locked_input_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "input"
            file.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                cs.checked(file, cs.sha(b"expected"))

    def test_clean_revision_required(self):
        with patch.object(cs, "git", return_value=b" M changed\n"), self.assertRaises(ValueError):
            cs.project()
