"""Check notice coverage against unpacked files, independent of the build OS."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/package"))
import runtime_notices as runtime


class RuntimeNotices(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = self.root / "_internal"
        self.licenses = self.root / "licenses"
        self.manifest = {"channel": "local-preview", "components": "licenses/components.json"}
        self.manifest["packages"] = dict.fromkeys(("pyinstaller", "pillow", "pyyaml", "defusedxml"), "1")
        self.manifest["build_packages"] = dict(self.manifest["packages"], setuptools="2")
        for name in ("Python.txt", "wheels/pillow/licenses/LICENSE", "wheels/pyyaml/licenses/LICENSE"):
            self.write(self.licenses / name)

    def write(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    def write_report(self, report):
        wheels = {name: [] for name in self.manifest["packages"]}
        (self.licenses / "components.json").write_text(json.dumps({"runtime": report, "wheels": wheels}))

    def collect(self, windows):
        report = runtime.collect(self.root, windows)
        self.write_report(report)
        runtime.verify(self.root, self.manifest, windows)
        return report

    def test_windows_runtime_and_external_vc(self):
        for name in ("python313.dll", "libcrypto-3-x64.dll",
                     "libssl-3-x64.dll", "libffi-8.dll", "_decimal.pyd", "_bz2.pyd", "pyexpat.pyd",
                     "_socket.pyd", "PIL/_imaging.cp313-win_amd64.pyd", "yaml/_yaml.cp313-win_amd64.pyd"):
            self.write(self.lib / name)
        report = self.collect(True)
        self.assertEqual(len(report["files"]), 10)
        self.assertEqual(report["files"]["_internal/_decimal.pyd"], ["CPython", "mpdecimal"])
        self.assertIn("OpenSSL-3", report["files"]["_internal/libssl-3-x64.dll"])
        self.assertNotIn("MSVC", report["components"])
        vc = report["external"]["MSVC"]
        self.assertEqual(vc["dlls"], ["vcruntime140.dll", "vcruntime140_1.dll"])
        self.assertEqual(vc["allowed_imports"]["_internal/python313.dll"], ["vcruntime140.dll"])
        self.assertEqual((self.root / vc["probe"]).read_bytes(), runtime.VC_PROBE.read_bytes())
        self.manifest["channel"] = "release"
        with self.assertRaises(ValueError):
            runtime.verify(self.root, self.manifest, True)

    def test_archive_rejects_omitted_external_vc_or_changed_probe(self):
        self.write(self.lib / "python313.dll")
        report = self.collect(True)
        self.write_report({k: v for k, v in report.items() if k != "external"})
        with self.assertRaisesRegex(ValueError, "notices"):
            runtime.verify(self.root, self.manifest, True)
        self.write_report(report)
        (self.root / "check-vc.ps1").write_text("exit 0")
        with self.assertRaisesRegex(ValueError, "probe"):
            runtime.verify(self.root, self.manifest, True)

    def test_release_requires_matching_readme_and_notice_channel(self):
        self.write(self.lib / "libpython3.13.dylib")
        self.manifest["channel"] = "release"
        report = runtime.collect(self.root, False, channel="release")
        self.assertEqual(report["distribution"], "release")
        self.assertTrue(report["components"]["Expat"]["review_required"])
        self.write_report(report)
        guide = self.root / "README.md"
        guide.write_bytes(runtime.RELEASE_GUIDE.read_bytes())
        runtime.verify(self.root, self.manifest, False)
        self.manifest["channel"] = "local-preview"
        with self.assertRaises(ValueError):
            runtime.verify(self.root, self.manifest, False)
        self.manifest["channel"] = "release"
        guide.write_bytes(b"preview")
        with self.assertRaisesRegex(ValueError, "README"):
            runtime.verify(self.root, self.manifest, False)

    def test_unknown_channel_is_rejected(self):
        self.write(self.lib / "python313.dll")
        with self.assertRaisesRegex(ValueError, "channel"):
            runtime.collect(self.root, True, channel="candidate")

    def test_wrong_runtime_package_version(self):
        self.write(self.lib / "python313.dll")
        self.collect(True)
        self.manifest["build_packages"]["pillow"] = "2"
        with self.assertRaisesRegex(ValueError, "package"):
            runtime.verify(self.root, self.manifest, True)

    def test_mac_dylibs_and_static_extensions(self):
        self.write(self.lib / "libpython3.13.dylib")
        self.write(self.lib / "PIL/.dylibs/libjpeg.62.4.0.dylib")
        self.write(self.lib / "PIL/_imaging.cpython-313-darwin.so")
        report = self.collect(False)
        self.assertIn("Expat", report["files"]["_internal/libpython3.13.dylib"])
        self.assertEqual(report["files"]["_internal/PIL/.dylibs/libjpeg.62.4.0.dylib"], ["pillow"])
        self.assertNotIn("MSVC", report["components"])

    def test_pillow_zlib_ng_is_not_cpython_zlib(self):
        self.write(self.lib / "python313.dll")
        for name in ("_imaging", "_imagingft", "_imagingcms"):
            self.write(self.lib / f"PIL/{name}.cp313-win_amd64.pyd")
        report = self.collect(True)
        for name in ("_imaging", "_imagingft"):
            self.assertIn("zlib-ng", report["files"][f"_internal/PIL/{name}.cp313-win_amd64.pyd"])
        self.assertEqual(report["files"]["_internal/PIL/_imagingcms.cp313-win_amd64.pyd"], ["pillow"])
        self.assertEqual(report["files"]["_internal/python313.dll"], ["CPython", "zlib"])
        self.assertIn("/2.3.3/", report["components"]["zlib-ng"]["reference_url"])
        self.assertIn("zlib-ng", runtime.known_files(False)["PIL/.dylibs/libz.1.3.1.zlib-ng.dylib"])

    def test_unknown_native_file_fails_at_collection_and_verification(self):
        self.write(self.lib / "python313.dll")
        self.collect(True)
        for name in ("new.dll", "subdir/_decimal.pyd", "PIL/_new.cp313-win_amd64.pyd", "VCRUNTIME140.DLL"):
            path = self.lib / name
            self.write(path)
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "unmapped"):
                    runtime.collect(self.root, True)
                with self.assertRaisesRegex(ValueError, "unmapped"):
                    runtime.verify(self.root, self.manifest, True)
            path.unlink()

    def test_archive_missing_record_and_replaced_or_missing_text(self):
        self.write(self.lib / "python313.dll")
        self.write(self.lib / "_bz2.pyd")
        report = self.collect(True)
        original = (self.licenses / "components.json").read_bytes()
        del report["files"]["_internal/_bz2.pyd"]
        self.write_report(report)
        with self.assertRaises(ValueError):
            runtime.verify(self.root, self.manifest, True)
        (self.licenses / "components.json").write_bytes(original)
        path = self.licenses / report["components"]["bzip2"]["texts"][0]
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            runtime.verify(self.root, self.manifest, True)
        path.unlink()
        with self.assertRaises(ValueError):
            runtime.verify(self.root, self.manifest, True)
