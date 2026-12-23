"""PNG normalization, KTEX conversion and independent header checks."""

import struct
from io import BytesIO
from pathlib import Path

from PIL import Image

from ..errors import Problem, limit
from . import backend
from .files import publish, read_bytes, staging
from .inspection import read_binary


def check_size(size):
    w, h = size
    limit(max(w, h), 8192, "side")
    limit(w * h, 12 * 1024 * 1024, "pixels")


def png_image(raw):
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise Problem("invalid_png", "缺少 PNG 文件头")
    if len(raw) >= 24 and raw[12:16] == b"IHDR":
        check_size(struct.unpack_from(">II", raw, 16))
    try:
        with Image.open(BytesIO(raw), formats=("PNG",)) as source:
            check_size(source.size)
            if getattr(source, "is_animated", False):
                raise Problem("animated_png", "请使用静态 PNG", status=2)
            source.verify()
        with Image.open(BytesIO(raw), formats=("PNG",)) as source:
            image = source.convert("RGBA")
            image.info.clear()
            return image
    except Image.DecompressionBombError:
        raise Problem("limit_exceeded", "PNG 尺寸超限", status=2) from None
    except (OSError, SyntaxError, ValueError, EOFError, struct.error):
        raise Problem("invalid_png", "PNG 数据或校验和错误") from None


def save_verified(image, path):
    # Never truncate an unexpected path left by the external converter.
    try:
        with path.open("xb") as output:
            image.save(output, format="PNG")
    except FileExistsError:
        raise Problem("stage_conflict", "暂存目录内已有同名文件或链接") from None
    actual = png_image(read_bytes(path))
    if actual.size != image.size or actual.tobytes() != image.tobytes():
        raise Problem("png_mismatch", "回读 PNG 像素不一致")


def tex_info(raw):
    warnings = []
    _, info = read_binary(raw, False, warnings, "ktex")
    if warnings:
        raise Problem(warnings[0], "不支持该 KTEX 布局", status=2)
    top = info["mips"][0]
    check_size((top["width"], top["height"]))
    return info


def encode(images, stage, binary, options):
    """A single input lets ktech generate levels. Atlas inputs already contain every level."""
    names = []
    for i, image in enumerate(images):
        name = f"m{i}.png"
        image.save(stage / name)
        names.append(name)
    flags = ["-c", options.compression, "-f", "lanczos"]
    if options.no_mipmaps:
        flags.append("--no-mipmaps")
    path = backend.run(binary, stage, [*flags, ",".join(names), "result.tex"], options.timeout)
    info = tex_info(read_bytes(path))
    w, h = images[0].size
    top = info["mips"][0]
    levels = 1 if options.no_mipmaps else max(w, h).bit_length()
    if (
        (top["width"], top["height"]) != (w, h)
        or info["format"].lower() != options.compression
        or info["mip_count"] != levels
    ):
        raise Problem("backend_mismatch", "生成的 KTEX 与请求的尺寸、格式或 mip 数不符")
    return path, info


def decode(raw, info, stage, binary, timeout):
    (stage / "input.tex").write_bytes(raw)
    result = backend.run(binary, stage, ["input.tex", "result.png"], timeout)
    image = png_image(read_bytes(result))
    top = info["mips"][0]
    if image.size != (top["width"], top["height"]):
        raise Problem("backend_mismatch", "PNG 与底层纹理的尺寸不符")
    return image


def describe(info, policy):
    top = info["mips"][0]
    return {
        "width": top["width"],
        "height": top["height"],
        "format": info["format"],
        "mip_count": info["mip_count"],
        "mip_policy": policy,
        "resize": "none",
        "alpha": "unpremultiply" if policy == "base_only" else "premultiply",
        "png": "RGBA8",
        "backend": "ktech",
        "secondary_clean_noise": policy not in ("none", "base_only") and info["mip_count"] > 1,
    }


def convert(options, binary):
    target = Path(options.out)
    pack = options.operation == "pack"
    if target.suffix.lower() != (".tex" if pack else ".png"):
        raise Problem("invalid_output", "输出扩展名与转换方向不符", status=2)
    with staging(target) as stage:
        raw = read_bytes(Path(options.file))
        if pack:
            result, info = encode([png_image(raw)], stage, binary, options)
            policy = "none" if options.no_mipmaps else "ktech_lanczos"
        else:
            info = tex_info(raw)
            image = decode(raw, info, stage, binary, options.timeout)
            result = stage / "image.png"
            save_verified(image, result)
            policy = "base_only"
        return describe(info, policy), publish(result, target)
