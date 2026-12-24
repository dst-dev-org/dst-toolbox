import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from samples import BLADE, GLOW, HAND, HERO, HIT, PAGE, anim, archive, build, complete, tex

ENTRY = Path(__file__).resolve().parents[1] / "bin" / "dst-toolbox"


class Commands(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="素材 test ")
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)
        self.input = self.cwd / "自制 样本.dat"
        self.input.write_bytes(complete())

    def invoke(self, *args):
        env = dict(os.environ, PATH="", HOME=str(self.cwd), PYTHONPATH="")
        return subprocess.run([sys.executable, "-I", "-S", "-B", ENTRY, *args],
                              cwd=self.cwd, env=env, capture_output=True, timeout=10)

    def report(self, status, *args):
        result = self.invoke("--json", *args)
        self.assertEqual(result.returncode, status, (result.stderr, result.stdout[:300]))
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout.count(b"\n"), 1)
        report = json.loads(result.stdout.decode("utf-8"))
        self.assertEqual(report["report_version"], 1)
        self.assertEqual(report["passed"], status == 0)
        self.assertEqual(report["code"] == "ok", status == 0)
        self.assertEqual(report["artifacts"], [])
        self.assertIsInstance(report["warnings"], list)
        self.assertIsInstance(report["data"], dict)
        self.assertNotIn(str(self.cwd), result.stdout.decode())
        return report

    def test_argument_diagnostics_never_copy_values(self):
        report = self.report(2, "assets", "tex", "pack", self.input, "--compression", "private-value")
        self.assertEqual(report["data"]["option"], "--compression")
        self.assertNotIn("private-value", str(report))
        report = self.report(2, "assets", "tex", "pack", self.input)
        self.assertEqual(report["data"]["required"], ["--out"])

    def test_entry(self):
        self.assertIn("assets.inspect", self.report(0, "capabilities")["data"]["actions"])
        self.report(0, "--version")
        self.report(0, "doctor")
        self.report(0, "doctor", "--for", "assets.validate")
        self.report(2, "doctor", "--for", "assets.build.pack")
        self.report(0, "assets", "--help")
        self.report(2, "assets", "inspect")
        self.report(2, "assets", "inspect", self.cwd / "private")
        self.report(2, "bad", self.cwd)
        self.assertEqual(self.invoke("assets", "inspect", self.input).returncode, 0)

    def test_details_read_only(self):
        before = self.input.read_bytes()
        report = self.report(0, "assets", "inspect", self.input.name, "--details")
        self.assertEqual(report["command"], "assets.inspect")
        data = report["data"]
        action = data["anim"]["animations"][0]
        self.assertEqual((action["bank_id"], action["bank"], action["facing"]), (HERO, "hero", 8))
        frame = action["frames"][0]
        self.assertEqual(frame["events"], [HIT])
        self.assertEqual([e["layer_id"] for e in frame["elements"]], [HAND, GLOW])
        self.assertEqual(frame["elements"][0]["matrix"], [1, 0, 0, 1, -3, 4])
        self.assertEqual(data["build"]["symbols"][0]["id"], BLADE)
        self.assertEqual(data["build"]["vertices"][0], [0, 0, 0, 0, 1, 0])
        self.assertEqual(data["textures"][PAGE]["mips"][1]["offset"], 60)
        self.report(0, "assets", "validate", self.input)
        self.assertEqual(list(self.cwd.iterdir()), [self.input])
        self.assertEqual(self.input.read_bytes(), before)

    def test_split(self):
        self.input.write_bytes(archive({"anim.bin": anim()}))
        other = self.cwd / "build.zip"
        other.write_bytes(archive({"build.bin": build(), PAGE: tex()}))
        self.report(0, "assets", "inspect", self.input)
        self.report(2, "assets", "validate", self.input)
        self.report(0, "assets", "validate", self.input, "--build", other)
        other.write_bytes(build(GLOW))
        self.report(1, "assets", "validate", self.input, "--build", other)

    def test_stage_and_diagnostics(self):
        self.input.write_bytes(archive({"anim.bin": anim(frame=2), "build.bin": build(), PAGE: tex()}))
        summary = self.report(0, "assets", "inspect", self.input)["data"]
        self.assertIn("symbol_frames", summary["not_checked"])
        self.assertNotIn("frames", summary["anim"]["animations"][0])
        failure = self.report(1, "assets", "validate", self.input)
        self.assertEqual(failure["code"], "missing_frame")
        self.assertEqual(failure["data"]["symbol_id"], BLADE)
        self.assertEqual(failure["data"]["build_frame"], 2)

    def test_unsupported_and_missing(self):
        self.input.write_bytes(b"ANIM\x09\x00\x00\x00")
        self.assertIn("unsupported_anim_version",
                      self.report(0, "assets", "inspect", self.input)["warnings"])
        self.report(2, "assets", "validate", self.input)
        self.input.write_bytes(archive({"build.bin": build()}))
        self.assertEqual(self.report(2, "assets", "validate", self.input)["data"]["pages"], [0])
        self.input.write_bytes(b"KTEX")
        self.report(1, "assets", "inspect", self.input)

    def test_json_unicode(self):
        self.input.write_bytes(archive({"中文\u2028名称": b""}))
        result = self.invoke("--json", "assets", "inspect", self.input)
        self.assertEqual(len(result.stdout.decode("utf-8").splitlines()), 1)
        self.assertEqual(json.loads(result.stdout)["data"]["members"], ["中文\u2028名称"])
