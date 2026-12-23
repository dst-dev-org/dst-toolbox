"""Bounded little-endian reads shared by the three binary formats."""

import math
import struct

from ..errors import Problem, limit


def strhash(value):
    """Klei hashes lowercase ASCII with unsigned 32-bit wraparound."""
    result = 0
    for byte in value.lower().encode("ascii"):
        result = (65599 * result + byte) & 0xFFFFFFFF
    return result


class Reader:
    def __init__(self, raw):
        self.raw = raw
        self.offset = 4  # The caller has checked the magic.
        self.warnings = []
        self.string_bytes = 0

    @property
    def remaining(self):
        return len(self.raw) - self.offset

    def require(self, size):
        if size > self.remaining:
            raise Problem("truncated", "数据不足", offset=self.offset,
                          expected=size, remaining=self.remaining)

    def read(self, fmt):
        fmt = "<" + fmt
        size = struct.calcsize(fmt)
        self.require(size)
        fields = struct.unpack_from(fmt, self.raw, self.offset)
        if "f" in fmt and not all(map(math.isfinite, fields)):
            raise Problem("non_finite", "浮点字段不是有限值", offset=self.offset)
        self.offset += size
        return fields

    def uint(self):
        return self.read("I")[0]

    def count(self, field, minimum_bytes, maximum):
        n = self.uint()
        self.require(n * minimum_bytes)
        limit(n, maximum, field)
        return n

    def string(self):
        size = self.count("string_bytes", 1, 4096)
        self.string_bytes += size
        limit(self.string_bytes, 2 * 1024 * 1024, "strings_total")
        start = self.offset
        self.offset += size
        try:
            return self.raw[start:self.offset].decode("utf-8")
        except UnicodeDecodeError:
            raise Problem("unsupported_encoding", "名称不是 UTF-8", status=2, offset=start) from None

    def finish(self):
        if self.remaining:
            raise Problem("trailing_bytes", "记录结束后仍有额外数据",
                          offset=self.offset, remaining=self.remaining)

    def names(self, referenced):
        # Some producers omit the whole table. An incomplete table is still an error.
        table = {}
        if self.remaining:
            for _ in range(self.count("names", 8, 65536)):
                key = self.uint()
                if key in table:
                    raise Problem("duplicate_name_id", "名称表 ID 重复", id=key)
                value = self.string()
                if value.isascii():
                    if strhash(value) != key:
                        raise Problem("name_id_mismatch", "名称与原始 ID 不匹配", id=key)
                elif "non_ascii_names_unchecked" not in self.warnings:
                    self.warnings.append("non_ascii_names_unchecked")
                table[key] = value
        self.finish()
        if not referenced.issubset(table):
            self.warnings.append("unresolved_names")
        return table
