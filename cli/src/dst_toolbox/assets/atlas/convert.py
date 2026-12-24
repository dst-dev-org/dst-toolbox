"""Stage one atlas page or its editable PNG folder and publish the whole set."""

import json
from pathlib import Path

from ...errors import Problem, limit
from .. import texture
from ..files import flat_name, publish, read_bytes, staging
from . import layout, manifest, xmlio


def pack(options, binary):
    target = Path(options.out)
    flat_name(options.name)
    flat_name(options.name + ".xml")
    isolate = getattr(options, "isolate_mips", False)
    if isolate and options.no_mipmaps:
        raise Problem("invalid_arguments", "--isolate-mips 与 --no-mipmaps 不能同时使用", status=2)
    # Eight base pixels keep 4×4 DXT blocks independent through mip level 1.
    alignment = 8 if isolate else 4
    directory, entries, original = manifest.sources(Path(options.file))
    policy = original if options.uv_policy == "auto" else options.uv_policy
    with staging(target) as stage:
        pixels = 0
        for item in entries:
            image = texture.png_image(read_bytes(directory / item["file"]))
            pixels += image.width * image.height
            limit(pixels, layout.MAX_SIDE**2, "atlas_pixels")
            item["image"] = image
        dimensions = layout.arrange(entries, alignment=alignment)
        chain = layout.mip_chain(entries, dimensions, options.no_mipmaps)
        result, info = texture.encode(chain, stage, binary, options)
        output = stage / "atlas"
        output.mkdir()
        filename = options.name + ".tex"
        result.rename(output / filename)
        path = output / (options.name + ".xml")
        xmlio.write(path, filename, dimensions, entries, policy)
        preview, warnings, _ = xmlio.preview(path)
        boxes = preview["candidates"][policy]["boxes"]
        if (
            warnings
            or preview["detected_policy"] != policy
            or [b["box"] for b in boxes] != [e["box"] for e in entries]
        ):
            raise Problem("atlas_mismatch", "写入后复核 XML 与纹理页不一致")
        data = texture.describe(info, "none" if options.no_mipmaps else "per_element_lanczos")
        data.update(
            uv_policy=policy,
            texture=filename,
            alignment_px=alignment,
            mip_tail_policy="none" if options.no_mipmaps else "box_on_shared_grid",
            elements=[{k: e[k] for k in ("name", "file", "box")} for e in entries],
        )
        return data, publish(output, target), []


def unpack(options, binary):
    target = Path(options.out)
    preview, warnings, raw = xmlio.preview(Path(options.file))
    if not preview["candidates"]:
        raise Problem(warnings[0], "缺少可读取的 KTEX 纹理页", status=2)
    policy = options.uv_policy
    if policy == "auto":
        policy = preview["detected_policy"]
        if policy == "uncertain":
            raise Problem("uv_policy_unknown", "请先 inspect 后指定 --uv-policy", status=2)
    chosen = preview["candidates"][policy]
    if not chosen["valid"]:
        raise Problem("invalid_box", "该策略产生空框或越界框")
    if chosen["max_residual_px"] > xmlio.EPSILON_PX:
        warnings.append("uv_rounded")
    entries = manifest.extracted(preview["elements"], chosen["boxes"])
    limit(
        sum((r - l) * (b - t) for l, t, r, b in (e["box"] for e in entries)),
        16 * 1024 * 1024,
        "extracted_pixels",
    )
    with staging(target) as stage:
        info = texture.tex_info(raw)
        image = texture.decode(raw, info, stage, binary, options.timeout)
        output = stage / "images"
        output.mkdir()
        for item in entries:
            tile = image.crop(item["box"])
            path = output / item["file"]
            texture.save_verified(tile, path)
        record = {"version": 1, "size": list(image.size), "uv_policy": policy, "elements": entries}
        path = output / "atlas.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest.sources(output)
        data = texture.describe(info, "base_only")
        data.update(
            uv_policy=policy, element_count=len(entries), max_residual_px=chosen["max_residual_px"]
        )
        return data, publish(output, target), warnings
