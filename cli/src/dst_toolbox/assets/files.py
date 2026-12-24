"""Bounded input snapshots and exclusive publication of one file or a complete directory."""

import ctypes
import errno
import hashlib
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ..errors import Problem, limit
from .paths import member_key


def is_link(path):
    """Treat POSIX symlinks and Windows junctions as links at this boundary."""
    path = Path(path)
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if is_junction is not None:
            return is_junction()
        if os.name == "nt":
            tag = getattr(path.lstat(), "st_reparse_tag", 0)
            return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0)
    except OSError:
        pass
    return False


def flat_name(name):
    if not isinstance(name, str) or "/" in name or not name.isprintable():
        raise Problem("unsafe_path", "需要不含目录的文件名")
    limit(len(name.encode("utf-8")), 240, "filename_bytes")
    return member_key(name)


def read_bytes(path, maximum=64 * 1024 * 1024):
    if is_link(path):
        raise Problem("unsafe_path", "资源不能是符号链接")
    if not path.is_file():
        raise Problem("input_unavailable", "缺少输入文件", status=2)
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    limit(len(raw), maximum, "input_bytes")
    return raw


@contextmanager
def staging(target):
    flat_name(target.name)
    if os.path.lexists(target):
        raise Problem("output_exists", "目标已存在，请指定新路径", status=2)
    if not target.parent.is_dir() or is_link(target.parent):
        raise Problem("output_unavailable", "请指定已有的普通父目录", status=2)
    with tempfile.TemporaryDirectory(prefix=".dst-", dir=target.parent) as root:
        yield Path(root)


def rename_new(source, target):
    # A prior exists() check alone does not exclude concurrent writers.
    if sys.platform == "win32":
        os.rename(source, target)  # Windows refuses replacement.
        return
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(source), os.fsencode(target)
    if sys.platform == "darwin":
        result = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise Problem("exclusive_rename_unavailable", "系统不支持排他提交", status=2)
    if result:
        number = ctypes.get_errno()
        if number in (errno.EEXIST, errno.ENOTEMPTY):
            raise FileExistsError
        raise OSError(number, os.strerror(number))


def publish(source, target):
    paths = sorted(source.iterdir()) if source.is_dir() else [source]
    artifacts = []
    for path in paths:
        name = target.name if path == source else f"{target.name}/{path.name}"
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        artifacts.append(
            {
                "path": name,
                "type": path.suffix[1:].lower(),
                "bytes": path.stat().st_size,
                "sha256": digest,
            }
        )
    try:
        rename_new(source, target)
    except FileExistsError:
        raise Problem("output_exists", "目标已存在，请指定新路径", status=2) from None
    return artifacts
