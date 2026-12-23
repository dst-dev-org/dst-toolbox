"""Draw candidate UV boxes without guessing the policy for conversion."""

from math import ceil, floor
from pathlib import Path

from PIL import Image, ImageDraw

from ...errors import Problem
from .. import texture
from ..files import publish, staging
from . import xmlio

ROW_HEIGHT = 14  # Fit 512 legend rows and the 640 px page within 8192 px.
COLORS = ("#62e6bf", "#ffbb66", "#b0a2ff", "#68cbff", "#ff839d")


def draw_panel(canvas, page, offset, policy, entries, candidate, scale):
    draw = ImageDraw.Draw(canvas)
    x0 = offset + 10
    y0 = 32
    canvas.alpha_composite(page, (x0, y0))
    draw.text((x0, 9), f"{policy}   residual {candidate['max_residual_px']:.4f} px", fill="white")
    for i, (item, region) in enumerate(zip(entries, candidate["boxes"], strict=True)):
        x, y, r, b = region["box"]
        color = COLORS[i % len(COLORS)]
        left, top = x0 + floor(x * scale[0]), y0 + floor(y * scale[1])
        right, bottom = x0 + ceil(r * scale[0]) - 1, y0 + ceil(b * scale[1]) - 1
        draw.rectangle((left, top, right, bottom), outline=color)
        if right - left >= 24 and bottom - top >= 15:
            draw.text((left + 2, top + 1), str(i), fill=color, stroke_width=1, stroke_fill="#17212d")
        label = item["name"].encode("ascii", "backslashreplace").decode()[:26]
        line = f"{i:03}  {label}    [{x}, {y}, {r}, {b}]"
        draw.text((x0, y0 + page.height + 8 + ROW_HEIGHT * i), line, fill=color)


def run(options, binary):
    target = Path(options.out)
    if target.suffix.lower() != ".png":
        raise Problem("invalid_output", "图集预览需要 PNG", status=2)
    with staging(target) as stage:
        data, warnings, raw = xmlio.preview(Path(options.file))
        candidates = data["candidates"]
        if not candidates:
            raise Problem(warnings[0], "需要可解码的配套 TEX", status=2)
        policy = data["detected_policy"] if options.uv_policy == "auto" else options.uv_policy
        policies = [k for k, c in candidates.items() if c["valid"]] if policy == "uncertain" else [policy]
        if not all(candidates[k]["valid"] for k in policies):
            raise Problem("invalid_box", "指定策略存在空框或越界框")
        page = texture.decode(raw, texture.tex_info(raw), stage, binary, options.timeout)
        w, h = page.size
        ratio = min(8, 640 / max(w, h))
        size = max(1, round(w * ratio)), max(1, round(h * ratio))
        page = page.resize(size, Image.Resampling.NEAREST)
        panel = max(380, page.width + 20)
        size = panel * len(policies), page.height + 52 + ROW_HEIGHT * len(data["elements"])
        texture.check_size(size)
        canvas = Image.new("RGBA", size, "#202c3b")
        for i, key in enumerate(policies):
            draw_panel(canvas, page, i * panel, key, data["elements"], candidates[key],
                       (page.width / w, page.height / h))
        path = stage / "preview.png"
        texture.save_verified(canvas, path)
        data.update(kind="atlas_preview", width=canvas.width, height=canvas.height, policies=policies,
                    texture_size=[w, h], texture_format=data["format"], format="PNG", not_checked=[])
        return data, publish(path, target), warnings
