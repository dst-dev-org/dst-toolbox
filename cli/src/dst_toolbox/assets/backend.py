"""Shared process boundary for native tools. User filenames never become its arguments."""

import hashlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from .. import __version__
from ..errors import Problem
from .files import is_link


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _JobBasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class _JobExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JobBasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _create_job = _kernel32.CreateJobObjectW
    _create_job.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _create_job.restype = wintypes.HANDLE
    _set_job_limits = _kernel32.SetInformationJobObject
    _set_job_limits.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _set_job_limits.restype = wintypes.BOOL
    _assign_job = _kernel32.AssignProcessToJobObject
    _assign_job.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _assign_job.restype = wintypes.BOOL
    _terminate_job = _kernel32.TerminateJobObject
    _terminate_job.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _terminate_job.restype = wintypes.BOOL
    _close_handle = _kernel32.CloseHandle
    _close_handle.argtypes = [wintypes.HANDLE]
    _close_handle.restype = wintypes.BOOL
    _resume_process = ctypes.WinDLL("ntdll").NtResumeProcess
    _resume_process.argtypes = [wintypes.HANDLE]
    _resume_process.restype = ctypes.c_long


def _windows_job(process):
    if os.name != "nt":
        return None
    job = _create_job(None, None)
    if not job:
        return None
    info = _JobExtendedLimits()
    info.BasicLimitInformation.LimitFlags = 0x2000 | 0x400  # KILL_ON_JOB_CLOSE | DIE_ON_UNHANDLED_EXCEPTION
    if not _set_job_limits(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        _close_handle(job)
        return None
    if not _assign_job(job, int(process._handle)):
        _close_handle(job)
        return None
    return job


def _resume_windows(process):
    status = _resume_process(int(process._handle))
    if status != 0:
        raise OSError(f"NtResumeProcess failed: {status}")


def _terminate_windows(process, job):
    """Reap the complete Windows process tree before reporting a timeout."""
    if not _terminate_job(job, 1):
        process.kill()  # Closing the job below also terminates its descendants.
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _verify(binary):
    """Check the requested tool only, so a missing sampler cannot disable textures."""
    manifest = binary.parent.parent / "manifest.json"
    try:
        if is_link(binary) or is_link(binary.parent) or is_link(manifest):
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


def _windows_executable(binary):
    """Bounded PE32+ header check, without launching an external tool."""
    try:
        with binary.open("rb") as stream:
            dos = stream.read(64)
            if len(dos) != 64 or dos[:2] != b"MZ":
                return False
            offset = int.from_bytes(dos[60:], "little")
            if offset < 64:
                return False
            stream.seek(offset)
            header = stream.read(24)
            if len(header) != 24 or header[:6] != b"PE\0\0\x64\x86":
                return False
            size = int.from_bytes(header[20:22], "little")
            flags = int.from_bytes(header[22:], "little")
            if size < 112 or (flags & 0x2002) != 2:  # executable, not a DLL
                return False
            optional = stream.read(size)
            return len(optional) == size and optional[:2] == b"\x0b\x02"
    except OSError:
        return False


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
    elif os.name == "nt" and not _windows_executable(binary):
        raise Problem("backend_unavailable", f"{name} 需要 Windows x64 可执行文件", status=2, available=False)
    return binary


def _environment(stage):
    # Avoid inheriting host ImageMagick policies, delegates or temp directories.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MAGICK_", "DYLD_", "LD_"))}
    env["MAGICK_TEMPORARY_PATH"] = str(Path(stage).absolute())
    return env


def invoke(binary, stage, args, timeout, *, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=None):
    options = {
        "cwd": stage,
        "env": _environment(stage) if env is None else env,
        "stdin": subprocess.DEVNULL,
        "stdout": stdout,
        "stderr": stderr,
        "start_new_session": os.name == "posix",
    }
    if os.name == "nt":
        # Bind the process to its job while still suspended, closing the
        # create-to-assign race in which a short-lived child could escape.
        options["creationflags"] = 0x00000004 | subprocess.CREATE_NO_WINDOW  # CREATE_SUSPENDED
    try:
        child = subprocess.Popen([str(binary), *args], **options)
    except OSError:
        raise Problem("backend_unavailable", "无法启动后端", status=2, backend=binary.stem,
                      available=False) from None
    with child as process:
        job = None
        if os.name == "nt":
            try:
                job = _windows_job(process)
                if not job:
                    raise Problem("backend_job_unavailable", "无法绑定 Windows Job，已停止后端",
                                  status=2, backend=binary.stem)
                _resume_windows(process)
            except BaseException:
                process.kill()
                if job:
                    _close_handle(job)
                raise
        try:
            return process.wait(timeout)
        except BaseException as exc:
            # Popen.__exit__ otherwise waits for the backend after Ctrl-C.
            if job:
                _terminate_windows(process, job)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    # macOS can report EPERM for a just-exited process group.
                    if process.poll() is None:
                        try:
                            process.kill()
                        except (PermissionError, ProcessLookupError):
                            pass
            if isinstance(exc, subprocess.TimeoutExpired):
                raise Problem("backend_timeout", "原生后端执行超时", status=2, backend=binary.stem) from None
            raise
        finally:
            if job:
                _close_handle(job)


def run(binary, stage, args, timeout):
    status = invoke(binary, stage, ["-q", *args], timeout)
    if status:
        raise Problem("backend_failed", "ktech 执行失败", status=2, native_exit=status)
    result = stage / args[-1]
    if not result.is_file() or is_link(result) or result.stat().st_nlink != 1:
        raise Problem("backend_output_missing", "ktech 没有生成独立的结果文件", status=2)
    return result
