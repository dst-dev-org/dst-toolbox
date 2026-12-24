"""Editable ANIM v4 and BILD v6 records. Preserve ordering and optional name tables."""

import json
import math
import struct
from io import BytesIO
from pathlib import Path

from ..errors import Problem, limit
from . import archive
from .json_fields import unique_fields
from .files import publish, read_bytes, staging
from .inspection import read_binary, read_zip
from .validation import validate

VERSIONS = {"anim": 4, "build": 6}
FRAME_FIELDS = ("framenum", "duration", "x", "y", "w", "h", "vertex_start", "vertex_count")


def require(condition, field):
    if not condition:
        raise Problem("invalid_record", "二进制记录字段、类型或范围不符", field=field)


def fields(value, keys):
    require(isinstance(value, dict) and value.keys() == set(keys.split()), keys)


def array(value, length=None):
    require(isinstance(value, (list, tuple)) and (length is None or len(value) == length), "array")
    return value


class Encoder:
    def __init__(self):
        self.stream = BytesIO()

    def write(self, fmt, *values):
        for field, value in zip(fmt, values, strict=True):
            if field == "f":
                require(type(value) in (int, float) and math.isfinite(value), "float32")
            else:
                require(type(value) is int, "unsigned")
        self.stream.write(struct.pack("<" + fmt, *values))

    def string(self, text):
        require(isinstance(text, str), "string")
        raw = text.encode("utf-8")
        limit(len(raw), 4096, "string_bytes")
        self.write("I", len(raw))
        self.stream.write(raw)

    def anim(self, doc):
        fields(doc, "kind version names animations")
        tracks = array(doc["animations"])
        limit(len(tracks), 8192, "animations")
        elements = events = count = 0
        for action in tracks:
            fields(action, "name bank_id facing fps frames")
            for frame in array(action["frames"]):
                fields(frame, "bounds events elements")
                elements += len(array(frame["elements"]))
                events += len(array(frame["events"]))
                count += 1
        limit(elements + events + count, 50000, "detail_records")
        self.write("IIII", elements, count, events, len(tracks))
        for track in tracks:
            self.string(track["name"])
            self.write("BIfI", track["facing"], track["bank_id"], track["fps"], len(track["frames"]))
            for frame in track["frames"]:
                self.write("ffffI", *array(frame["bounds"], 4), len(frame["events"]))
                for event in frame["events"]:
                    self.write("I", event)
                self.write("I", len(frame["elements"]))
                for item in frame["elements"]:
                    fields(item, "symbol_id frame layer_id matrix z")
                    self.write("IIIfffffff", item["symbol_id"], item["frame"], item["layer_id"],
                               *array(item["matrix"], 6), item["z"])

    def build(self, doc):
        fields(doc, "kind version names name pages symbols vertices")
        symbols = array(doc["symbols"])
        limit(len(symbols), 32768, "symbols")
        limit(len(array(doc["pages"])), 512, "pages")
        count = 0
        for symbol in symbols:
            fields(symbol, "id frames")
            count += len(array(symbol["frames"]))
        limit(count, 100000, "build_frames")
        self.write("II", len(symbols), count)
        self.string(doc["name"])
        self.write("I", len(array(doc["pages"])))
        for page in doc["pages"]:
            self.string(page)
        for symbol in symbols:
            self.write("II", symbol["id"], len(symbol["frames"]))
            for frame in symbol["frames"]:
                fields(frame, " ".join(FRAME_FIELDS))
                self.write("IIffffII", *(frame[k] for k in FRAME_FIELDS))
        vertices = array(doc["vertices"])
        limit(len(vertices), 100000, "detail_vertices")
        self.write("I", len(vertices))
        for vertex in vertices:
            self.write("ffffff", *array(vertex, 6))


def encode(doc):
    require(isinstance(doc, dict), "document")
    kind = doc.get("kind")
    require(kind in ("anim", "build"), "kind")
    if type(doc.get("version")) is not int or doc["version"] != VERSIONS[kind]:
        raise Problem("unsupported_version", "只支持 ANIM v4 和 BILD v6", status=2)
    writer = Encoder()
    writer.stream.write(b"ANIM" if kind == "anim" else b"BILD")
    writer.write("I", doc["version"])
    try:
        if kind == "anim":
            writer.anim(doc)
        else:
            writer.build(doc)
        if doc["names"] is not None:
            limit(len(array(doc["names"])), 65536, "names")
            writer.write("I", len(doc["names"]))
            for item in doc["names"]:
                fields(item, "id name")
                writer.write("I", item["id"])
                writer.string(item["name"])
    except (struct.error, OverflowError, UnicodeError):
        raise Problem("invalid_record", "数值超出二进制范围或名称编码无效") from None
    return writer.stream.getvalue()


def document(kind, data):
    """Drop derived counts, direction labels and resolved aliases from the editable form."""
    doc = {"kind": kind, "version": data["version"],
           "names": [{"id": k, "name": v} for k, v in data["names"].items()]}
    if kind == "anim":
        doc["animations"] = [{key: track[key] for key in ("name", "bank_id", "facing", "fps", "frames")}
                             for track in data["animations"]]
    else:
        doc.update(name=data["name"], pages=data["pages"], vertices=data["vertices"])
        doc["symbols"] = [{"id": s["id"], "frames": s["frames"]} for s in data["symbols"]]
    return doc


def decode(raw, kind, warnings):
    actual, data = read_binary(raw, True, warnings, kind)
    if actual not in VERSIONS or data["version"] != VERSIONS[actual]:
        raise Problem("unsupported_version", "只支持 ANIM v4 和 BILD v6", status=2)
    doc = document(actual, data)
    # An omitted table and a zero-length table differ by a uint32 count.
    if not doc["names"] and len(encode(doc)) == len(raw) + 4:
        doc["names"] = None
    return doc


def checked_zip(path, parts, warnings):
    archive.write_zip(path, parts)
    actual = {}
    data = read_zip(read_bytes(path), True, warnings, payloads=actual)
    if actual != parts:
        raise Problem("archive_mismatch", "回读 ZIP 成员不符")
    if data["kind"] == "anim":
        warnings.append("missing_build")
    else:
        validate(data, warnings)
    return data


def convert(options):
    export = options.operation == "export"
    target = Path(options.out)
    ext = ".json" if export else ".zip" if options.base else ".bin"
    if target.suffix.lower() != ext:
        raise Problem("invalid_output", f"输出需要 {ext} 扩展名", status=2)
    warnings = []
    with staging(target) as stage:
        path = stage / ("result" + ext)
        raw = read_bytes(Path(options.file))
        if export:
            if raw.startswith(b"PK"):
                if not options.kind:
                    raise Problem("missing_kind", "从 ZIP 导出时请指定 --kind", status=2)
                raw = dict(archive.members(raw)).get(options.kind + ".bin")
                if raw is None:
                    raise Problem("missing_member", "ZIP 缺少所选成员", status=2)
            doc = decode(raw, options.kind, warnings)
            content = json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False).encode() + b"\n"
            limit(len(content), archive.MAX_INPUT, "json_bytes")
            path.write_bytes(content)
            if encode(json.loads(read_bytes(path))) != raw:
                raise Problem("record_mismatch", "JSON 回编与原始字节不符")
        else:
            try:
                doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
            except (ValueError, RecursionError):
                raise Problem("invalid_record", "需要有效的 UTF-8 JSON") from None
            raw = encode(doc)
            kind = doc["kind"]
            if encode(decode(raw, kind, warnings)) != raw:
                raise Problem("record_mismatch", "二进制回读不一致")
            if options.base:
                parts = dict(archive.members(read_bytes(Path(options.base))))
                member = kind + ".bin"
                if member not in parts:
                    raise Problem("missing_member", "基础包缺少对应成员", status=2)
                parts[member] = raw
                checked_zip(path, parts, warnings)
            else:
                path.write_bytes(raw)
        report = {"kind": "binary", "format": "ANIM" if doc["kind"] == "anim" else "BILD",
                  "version": doc["version"], "bytes": len(raw)}
        return report, publish(path, target), list(dict.fromkeys(warnings))
