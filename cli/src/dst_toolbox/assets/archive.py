"""Read a flat game ZIP without extracting anything. Check all members, even extras."""

from copy import copy
from io import BytesIO
import stat
import struct
import warnings
import zipfile
import zlib

from ..errors import Problem, limit
from .paths import member_key

MIB = 1024 * 1024
MAX_INPUT = 64 * MIB
# DEFLATE can repeat 258 bytes with two one-bit codes (1032:1) on near-empty pages.
MAX_DEFLATE_RATIO = 1032


def check_directory(raw):
    # Bound the central directory before ZipFile allocates one ZipInfo per entry.
    pos = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
    if pos < 0 or pos + 22 > len(raw):
        raise Problem("invalid_zip", "缺少完整 ZIP 结束记录")
    disk, first, local, count, size, start, comment = struct.unpack_from("<4H2IH", raw, pos + 4)
    if disk or first or local != count or 0xFFFFFFFF in (start, size):
        raise Problem("unsupported_zip", "只支持常规单卷 ZIP", status=2)
    if start + size != pos:
        raise Problem("invalid_zip", "ZIP 目录偏移或长度不符")
    if pos + 22 + comment != len(raw):
        raise Problem("invalid_zip", "ZIP 注释长度不符")
    limit(count, 512, "members")
    limit(size, 512 * 1024, "directory_bytes")
    return count, start


def checked_key(info):
    key = member_key(info.orig_filename.removesuffix("/"))
    # 0x7075 can change the effective name on some Python versions.
    if info.filename != info.orig_filename:
        raise Problem("invalid_zip", "ZIP 原始名称与有效名称不一致")
    extra = memoryview(info.extra)
    while len(extra) >= 4:
        field, size = struct.unpack_from("<HH", extra)
        if field == 0x7075 and extra[9:4 + size] != info.filename.encode("utf-8"):
            raise Problem("invalid_zip", "ZIP 成员存在名称别名")
        extra = extra[4 + size:]
    return key


def check_members(items, directory_start, max_expanded=128 * MIB):
    keys = set()
    expanded = 0
    for info in items:
        key = checked_key(info)
        if info.header_offset + 30 + info.compress_size > directory_start:
            raise Problem("invalid_zip", "成员偏移或长度越界")
        if info.compress_type == zipfile.ZIP_STORED and info.file_size != info.compress_size:
            raise Problem("invalid_zip", "未压缩成员长度不一致")
        if key in keys:
            raise Problem("duplicate_member", "ZIP 成员名冲突")
        keys.add(key)
        mode = stat.S_IFMT(info.external_attr >> 16)
        if mode not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG):
            raise Problem("unsafe_member", "拒绝链接或特殊文件")
        if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise Problem("unsupported_zip", "不支持加密或该 ZIP 压缩方式", status=2)
        if info.is_dir() and info.file_size:
            raise Problem("invalid_zip", "目录成员含有数据")
        expanded += info.file_size
        limit(info.file_size, MAX_INPUT, "member_bytes")
        limit(expanded, max_expanded, "expanded_bytes")
        limit(info.file_size, max(1024, info.compress_size * MAX_DEFLATE_RATIO), "compression_ratio")


def members(raw, *, expected=None, max_expanded=128 * MIB):
    count, start = check_directory(raw)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            source = zipfile.ZipFile(BytesIO(raw))
        with source as archive:
            items = archive.infolist()
            if len(items) != count:
                raise Problem("invalid_zip", "ZIP 成员数不符")
            if expected is not None and (count != len(expected) or set(archive.namelist()) != expected):
                raise Problem("invalid_zip", "ZIP 成员与预期不符")
            check_members(items, start, max_expanded)
            for info in items:
                # ZipExtFile otherwise clips output to the declared length before CRC.
                probe = copy(info)
                probe.file_size += 1
                with archive.open(probe) as stream:
                    data = stream.read(probe.file_size)
                if len(data) != info.file_size:
                    raise Problem("invalid_zip", "ZIP 成员长度不符")
                if not info.is_dir():
                    yield info.filename, data
    except NotImplementedError:
        raise Problem("unsupported_zip", "不支持该 ZIP 特性", status=2) from None
    except (zipfile.BadZipFile, EOFError, UnicodeError, zlib.error, struct.error, ValueError,
            UserWarning, OverflowError):
        raise Problem("invalid_zip", "ZIP 目录、压缩数据或 CRC 错误") from None


def write_zip(path, payloads):
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED, allowZip64=False) as output:
        for name, raw in sorted(payloads.items()):
            entry = zipfile.ZipInfo(name)  # fixed timestamp
            entry.external_attr = 0o100644 << 16
            output.writestr(entry, raw, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
