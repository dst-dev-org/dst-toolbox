"""Compare all 1..14 combinations against the independent M1 KTEX reader."""

import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from dst_toolbox.assets import examine
from dst_toolbox.errors import Problem

binary = Path(sys.argv[1]).resolve()
bad = []
with tempfile.TemporaryDirectory() as cwd:
    for w in range(1, 15):
        for h in range(1, 15):
            Image.new("RGBA", (w, h), (205, 80, 36, 128)).save(Path(cwd) / "case.png")
            subprocess.run([binary, "-q", "case.png", "case.tex"], cwd=cwd, check=True, timeout=10)
            try:
                data, _ = examine(Path(cwd) / "case.tex", validating=True)
                mips = data["ktex"]["mips"]
                if len(mips) == max(w, h).bit_length() and (mips[0]["width"], mips[0]["height"]) == (
                    w,
                    h,
                ):
                    continue
            except Problem:
                pass
            bad.append((w, h))
print(f"{196 - len(bad)}/196 passed, first mismatches {bad[:4]}")
sys.exit(bool(bad))
