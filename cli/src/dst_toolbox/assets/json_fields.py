"""Reject ambiguous keys in authored manifests and binary records."""

from ..errors import Problem


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Problem("invalid_manifest", "清单中出现重复字段")
    return result
