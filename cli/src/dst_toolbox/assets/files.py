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
    """Check each component before following it, including parents of new files."""
    path = Path(path)
    # Win32 can collapse missing parents before opening a file. Refuse
    # ambiguous spellings before the first missing component stops lstat.
    if sys.platform == "win32" and ".." in path.parts:
        return True
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode):
                # Only macOS's own top-level temporary directory aliases.
                if (sys.platform == "darwin" and part in (Path("/tmp"), Path("/var"))
                        and info.st_uid == 0 and part.resolve(strict=True) == Path("/private") / part.name):
                    continue
                return True
            if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return True
        except (FileNotFoundError, NotADirectoryError):
            return False
        except (OSError, RuntimeError):
            return True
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
    _check_output_parent(target)
    if os.path.lexists(target):
        raise Problem("output_exists", "目标已存在，请指定新路径", status=2)
    if not target.parent.is_dir():
        raise Problem("output_unavailable", "请指定已有的普通父目录", status=2)
    with tempfile.TemporaryDirectory(prefix=".dst-", dir=target.parent) as root:
        yield Path(root)


def _check_output_parent(target):
    if is_link(target.parent):
        raise Problem("output_unavailable", "输出目录不能经过链接", status=2)


def rename_new(source, target):
    # A prior exists() check alone does not exclude concurrent writers.
    if sys.platform == "win32":
        os.rename(source, target)  # Windows refuses replacement.
        return
    src, dst = os.fsencode(source), os.fsencode(target)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin":
            result = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
        elif sys.platform.startswith("linux"):
            result = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
        else:
            raise Problem("exclusive_rename_unavailable", "系统不支持排他提交", status=2)
    except (AttributeError, OSError):
        raise Problem("exclusive_rename_unavailable", "系统不支持排他提交", status=2) from None
    if result:
        number = ctypes.get_errno()
        if number in (errno.EEXIST, errno.ENOTEMPTY):
            raise FileExistsError
        if number in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
            raise Problem("exclusive_rename_unavailable", "文件系统不支持排他提交", status=2)
        raise OSError(number, os.strerror(number))


def publish(source, target):
    _check_output_parent(target)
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
    except OSError as exc:
        raise Problem("output_unavailable", "无法发布到目标路径", status=2, errno=exc.errno) from None
    return artifacts
