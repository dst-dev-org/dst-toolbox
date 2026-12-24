"""Build the pinned Lua parser into the same staging layout on both hosts."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

CRATE = Path(__file__).resolve().parents[3] / "scripts/fullmoon-dst"


def build(run):
    windows = sys.platform == "win32"
    exe = "fullmoon-dst.exe" if windows else "fullmoon-dst"
    target = "x86_64-pc-windows-gnu" if windows else "aarch64-apple-darwin"
    cargo = ["cargo"]
    if windows:
        # Use the GNU host tools too, so no Visual Studio linker is needed.
        channel = tomllib.loads((CRATE / "rust-toolchain.toml").read_text(encoding="utf-8"))["toolchain"]["channel"]
        cargo.append(f"+{channel}-{target}")
    output = run / "cargo"
    env = os.environ.copy()
    prefixes = {
        Path.home(): "/builder",
        Path(env.get("CARGO_HOME") or Path.home() / ".cargo"): "/cargo",
        CRATE: "/src",
        run: "/build",
    }
    flags = [f"--remap-path-prefix={path}={alias}" for path, alias in prefixes.items()]
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    env["CARGO_PROFILE_RELEASE_STRIP"] = "symbols"
    subprocess.run([*cargo, "build", "--release", "--locked", "--target", target,
                    "--target-dir", output], cwd=CRATE, env=env, check=True)
    shutil.copy(output / target / "release" / exe, run / "backend" / exe)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
