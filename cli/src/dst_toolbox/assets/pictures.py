"""Deterministic RGBA canvas fitting. These presets are defaults, not engine limits."""

from pathlib import Path
import re

from PIL import Image, ImageOps

from ..errors import Problem
from . import texture
from .files import publish, read_bytes, staging

PRESETS = {"inventory": (64, 64), "map": (32, 32), "portrait": (256, 256)}


def render(options):
    if options.size is not None:
        match = re.fullmatch(r"([1-9][0-9]{0,4})[xX]([1-9][0-9]{0,4})", options.size)
        if not match:
            raise Problem("invalid_size", "尺寸应为正整数 WIDTHxHEIGHT", status=2)
        size = tuple(map(int, match.groups()))
    else:
        size = PRESETS[options.preset]
    texture.check_size(size)
    padding = options.padding
    if padding < 0 or padding * 2 >= min(size):
        raise Problem("invalid_padding", "边距超出可用画布", status=2)
    target = Path(options.out)
    if target.suffix.lower() != ".png":
        raise Problem("invalid_output", "图片处理只输出 PNG", status=2)
    with staging(target) as stage:
        image = texture.png_image(read_bytes(Path(options.file)))
        original = image.size
        if options.trim:
            box = image.getchannel("A").getbbox()
            if not box:
                raise Problem("empty_image", "没有可裁切的可见像素")
            image = image.crop(box)
        if options.flip_x:
            image = ImageOps.mirror(image)
        if options.flip_y:
            image = ImageOps.flip(image)
        w, h = (n - 2 * padding for n in size)
        method = Image.Resampling.NEAREST if options.nearest else Image.Resampling.LANCZOS
        if options.fit == "cover":
            image = ImageOps.fit(image, (w, h), method=method)
        else:
            ratio = min(w / image.width, h / image.height)
            image = image.resize(tuple(max(1, round(n * ratio)) for n in image.size), method)
        offset = ((size[0] - image.width) // 2, (size[1] - image.height) // 2)
        result = Image.new("RGBA", size)
        result.paste(image, offset)
        path = stage / "image.png"
        texture.save_verified(result, path)
        data = {"kind": "image", "format": "PNG", "width": size[0], "height": size[1],
                "source_size": original, "content_size": image.size, "offset": offset,
                "fit": options.fit, "preset": options.preset}
        return data, publish(path, target), []
