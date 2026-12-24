"""Negative controls for the synthetic QA gate, independent of native tools."""

from copy import deepcopy
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/package/qa_windows.py"


@unittest.skipUnless(importlib.util.find_spec("PIL"), "requires Pillow")
class QualityGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("qa_windows", SCRIPT)
        cls.qa = importlib.util.module_from_spec(spec)
        original = sys.path[:]
        try:
            spec.loader.exec_module(cls.qa)
        finally:
            sys.path[:] = original

    def test_reject_regressions(self):
        for compression, limits in self.qa.LIMITS.items():
            boundary = {channel: {"mae": mean, "max": peak} for channel, (mean, peak) in limits.items()}
            self.qa.check_metrics(compression, boundary)
            for channel in ("alpha", "black", "white"):
                for field in ("mae", "max"):
                    with self.subTest(compression=compression, channel=channel, field=field):
                        bad = deepcopy(boundary)
                        bad[channel][field] += 1
                        with self.assertRaises(AssertionError):
                            self.qa.check_metrics(compression, bad)

    def test_black_output_is_not_accepted(self):
        white = self.qa.Image.new("RGBA", (33, 19), "white")
        black = self.qa.Image.new("RGBA", (33, 19), "black")
        metrics = self.qa.texture_metrics(white, black)
        for compression in ("rgba", "dxt5"):
            with self.assertRaises(AssertionError):
                self.qa.check_metrics(compression, metrics)

    def test_refuses_optimized_python(self):
        run = subprocess.run([sys.executable, "-B", "-O", SCRIPT, "missing", "unused"],
                             capture_output=True, timeout=15)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(b"without -O", run.stderr)
