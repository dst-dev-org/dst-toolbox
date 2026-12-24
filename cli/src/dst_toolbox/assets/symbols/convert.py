"""Convert a verified game ZIP to an editable Build and back without resampling ANIM."""

from pathlib import Path

from ...errors import Problem, limit
from .. import archive, texture
from ..files import publish, read_bytes, staging
from ..inspection import read_zip
from ..validation import validate
from . import bounds, project, writer


def open_package(raw):
    payloads = {}
    warnings = []
    data = read_zip(raw, True, warnings, payloads=payloads)
    if data["kind"] == "anim":
        raise Problem("missing_build", "需要同一 ZIP 内的 build.bin 和配套纹理", status=2)
    validate(data, warnings)
    pages = page_info(data, payloads)
    symbols = project.describe(data["build"], pages)
    return data, payloads, pages, symbols, warnings


def page_info(data, payloads):
    build = data["build"]
    extras = set(payloads) - {"anim.bin", "build.bin", *build["pages"]}
    if extras:
        raise Problem(
            "unsupported_members", "仅支持包含 Build、配套纹理及可选 ANIM 的 ZIP", status=2, count=len(extras)
        )
    pages = []
    pixels = 0
    for name in build["pages"]:
        info = data["textures"][name]
        top = info["mips"][0]
        w, h = top["width"], top["height"]
        texture.check_size((w, h))
        pixels += w * h
        limit(pixels, 32 * 1024 * 1024, "page_pixels")
        pages.append(
            {
                "name": name,
                "width": w,
                "height": h,
                "format": info["format"],
                "mip_count": info["mip_count"],
                "sha256": project.digest(payloads[name]),
            }
        )
    return pages


def summary(data, payloads, pages):
    build = data["build"]
    return {
        "kind": "build",
        "name": build["name"],
        "symbol_count": build["symbol_count"],
        "frame_count": build["frame_count"],
        "vertex_count": build["vertex_count"],
        "pages": pages,
        "anim_sha256": project.digest(payloads.get("anim.bin")),
        "checks": data["checks"] + ["rectangular_mesh"],
    }


def decode_pages(data, payloads, stage, binary, timeout):
    images = []
    for i, name in enumerate(data["build"]["pages"]):
        work = stage / f"decode{i}"
        work.mkdir()
        images.append(
            texture.decode(payloads[name], data["textures"][name], work, binary, timeout)
        )
    return images


def unpack(options, binary):
    target = Path(options.out)
    with staging(target) as stage:
        raw = read_bytes(Path(options.file))
        data, payloads, pages, symbols, warnings = open_package(raw)
        images = decode_pages(data, payloads, stage, binary, options.timeout)
        folder = stage / "edit"
        folder.mkdir()
        project.save(folder, raw, payloads, data["build"], pages, symbols, images)
        result = summary(data, payloads, pages)
        result["source_sha256"] = project.digest(raw)
        return result, publish(folder, target), warnings


def geometry(build):
    return {
        (key, f["framenum"]): (f["duration"], f["w"], f["h"], f["x"], f["y"])
        for key, f in project.frames(build["symbols"])
    }


def check_layout(symbols, entries):
    """Compare recovered triangle mappings with the pre-serialization pixel layout."""
    for key, frame in project.frames(symbols):
        item = entries[key, frame["framenum"]]
        x, y = item["box"][:2]
        expected = [
            {"page": item["page"], "box": [l, t, r, b], "source": [x + l, y + t, x + r, y + b]}
            for l, t, r, b in item["regions"]
        ]
        if frame["rectangles"] != expected:
            raise Problem(
                "layout_mismatch", "回读顶点未对应原排图区域", symbol_id=key, frame=frame["framenum"]
            )


def verify(rebuilt, entries, anim_raw, raw):
    data, payloads, pages, symbols, warnings = open_package(raw)
    actual = data["build"]
    if payloads.get("anim.bin") != anim_raw:
        raise Problem("anim_mismatch", "回读 ANIM 字节不一致")
    if (
        actual["name"] != rebuilt["name"]
        or actual["names"] != rebuilt["names"]
        or {s["id"] for s in actual["symbols"]} != {s["id"] for s in rebuilt["symbols"]}
    ):
        raise Problem("identity_mismatch", "Build 名称或 Symbol ID 改变")
    expected = geometry(rebuilt)
    received = geometry(actual)
    if received.keys() != expected.keys() or any(
        abs(a - b) > 0.001 for key in expected for a, b in zip(expected[key], received[key])
    ):
        raise Problem("geometry_mismatch", "重建后帧区间或几何变化")
    check_layout(symbols, entries)
    return summary(data, payloads, pages), warnings, data


def write_checked(stage, binary, options, build, entries, anim_raw):
    """Create and read back the complete archive before either caller publishes it."""
    payloads = writer.render(entries.values(), stage, binary, options)
    payloads["build.bin"] = writer.binary_build(build, list(payloads), entries)
    if anim_raw is not None:
        payloads["anim.bin"] = anim_raw
    output = stage / "result.zip"
    archive.write_zip(output, payloads)
    result, warnings, data = verify(build, entries, anim_raw, read_bytes(output))
    result["mip_policy"] = "none" if options.no_mipmaps else "per_element_lanczos"
    result["mip_tail_policy"] = "none" if options.no_mipmaps else "box_on_shared_grid"
    return output, result, warnings, data


def zip_target(filename):
    target = Path(filename)
    if target.suffix.lower() != ".zip":
        raise Problem("invalid_output", "输出须为 ZIP", status=2)
    return target


def pack(options, binary):
    target = zip_target(options.out)
    with staging(target) as stage:
        job = project.load(Path(options.file), options.allow_resize)
        output, result, warnings, data = write_checked(
            stage, binary, options, job.rebuilt, job.entries, job.anim_raw
        )
        warnings.extend(job.warnings)
        bbox = bounds.compare(job.anim, job.original, data["build"])
        if bbox.get("preexisting_outside"):
            warnings.append("bbox_preexisting")
        if bbox.get("changed_frames"):
            if options.strict:
                raise Problem("bbox_changed", "新几何超出原包围盒或中心偏移", bbox=bbox)
            warnings.append("bbox_changed")
        result.update(
            edits=job.edits,
            bbox=bbox,
            anim_preserved=True if job.anim is not None else None,
        )
        return result, publish(output, target), list(dict.fromkeys(warnings))
