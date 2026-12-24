"""Explicit process boundary for ktech. User filenames never become its arguments."""

import hashlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from .. import __version__
from ..errors import Problem


def _verify(binary):
    """Check the requested tool only, so a missing sampler cannot disable textures."""
    manifest = binary.parent.parent / "manifest.json"
    try:
        if binary.is_symlink() or binary.parent.is_symlink() or manifest.is_symlink():
            raise ValueError
        index = json.loads(manifest.read_text(encoding="utf-8"))
        if index["cli_version"] != __version__:
            raise ValueError
        expected = index["files"]["backend/" + binary.name]
        with binary.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise Problem("backend_integrity", "随包后端与清单不符，请重新解压完整目录",
                      status=2, backend=binary.stem, available=False) from None


def resolve(root, name="ktech"):
    bundled = None
    if getattr(sys, "frozen", False):
        bundled = Path(sys.executable).resolve().parent / "backend"
        if root is None:
            root = bundled
    if not root or not Path(root).is_absolute():
        raise Problem(
            "backend_required", f"用 --backend-root 指定 {name} 所在的绝对目录", status=2, available=False
        )
    binary = Path(root) / (name + ".exe" if os.name == "nt" else name)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise Problem("backend_unavailable", f"指定目录中没有可执行的 {name}", status=2, available=False)
    # SCML operations resolve sibling tools through the selected ktech parent.
    if bundled is not None and bundled.is_dir() and bundled.samefile(binary.parent):
        binary = bundled / binary.name
        _verify(binary)
    return binary


def invoke(binary, stage, args, timeout):
    with subprocess.Popen(
        [str(binary), *args],
        cwd=stage,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
    ) as process:
        try:
            status = process.wait(timeout)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            raise Problem("backend_timeout", "原生后端执行超时", status=2, backend=binary.stem) from None
    return status


def run(binary, stage, args, timeout):
    status = invoke(binary, stage, ["-q", *args], timeout)
    if status:
        raise Problem("backend_failed", "ktech 执行失败", status=2, native_exit=status)
    result = stage / args[-1]
    if not result.is_file() or result.is_symlink() or result.stat().st_nlink != 1:
        raise Problem("backend_output_missing", "ktech 没有生成独立的结果文件", status=2)
    return result
