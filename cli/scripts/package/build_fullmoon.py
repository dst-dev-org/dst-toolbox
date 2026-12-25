"""Build the pinned Lua parser into the same staging layout on both hosts."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

CRATE = Path(__file__).resolve().parents[3] / "scripts/fullmoon-dst"
WINDOWS_TARGET = "x86_64-pc-windows-gnu"


def windows_channel():
    lock = tomllib.loads((CRATE / "rust-toolchain.toml").read_text(encoding="utf-8"))
    return f"+{lock['toolchain']['channel']}-{WINDOWS_TARGET}"


def linker():
    gcc = Path(os.environ["MINGW_ROOT"]) / "bin/gcc.exe"
    if not gcc.is_file():
        raise FileNotFoundError(gcc)
    return gcc


def probe_windows(run):
    """Check the pinned host tools, installed target libraries and actual linker."""
    gcc = linker()
    channel = windows_channel()
    subprocess.run(["cargo", channel, "--version"], cwd=CRATE, check=True, timeout=60)
    with tempfile.TemporaryDirectory(dir=run) as temp:
        output = Path(temp) / "probe.exe"
        subprocess.run(["rustc", channel, "--target", WINDOWS_TARGET, "-C", f"linker={gcc}",
                        "--crate-name", "probe", "-", "-o", output],
                       cwd=temp, input=b"fn main() {}", check=True, timeout=60)
        if not output.is_file():
            raise RuntimeError("Rust linker produced no executable")


def build(run):
    windows = sys.platform == "win32"
    exe = "fullmoon-dst.exe" if windows else "fullmoon-dst"
    target = WINDOWS_TARGET if windows else "aarch64-apple-darwin"
    cargo = ["cargo"]
    output = run / "cargo"
    env = os.environ.copy()
    if windows:
        cargo.append(windows_channel())
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"] = str(linker())
    prefixes = {
        Path.home(): "/builder",
        Path(env.get("CARGO_HOME") or Path.home() / ".cargo"): "/cargo",
        CRATE: "/src",
        run: "/build",
    }
    flags = [f"--remap-path-prefix={path}={alias}" for path, alias in prefixes.items()]
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    env["CARGO_PROFILE_RELEASE_STRIP"] = "symbols"
    # Only the final executable should write this map, never a dependency or build script.
    link_map = output / "fullmoon-dst.map"
    switch = "-Map" if windows else "-map"
    subprocess.run([*cargo, "rustc", "--bin", "fullmoon-dst", "--release", "--locked", "--target", target,
                    "--target-dir", output, "--", "-C", "link-arg=-Xlinker", "-C", f"link-arg={switch}",
                    "-C", "link-arg=-Xlinker", "-C", f"link-arg={link_map}"],
                   cwd=CRATE, env=env, check=True)
    shutil.copy(output / target / "release" / exe, run / "backend" / exe)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe-windows"]:
        probe_windows(Path(sys.argv[2]).resolve())
    else:
        build(Path(sys.argv[1]).resolve())
