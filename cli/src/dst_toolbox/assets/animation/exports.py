"""Bounded, verified animation outputs. All paths belong to a private staging area."""

from hashlib import sha256
from math import ceil, floor, sqrt

from PIL import GifImagePlugin, Image, ImageDraw

from ...errors import Problem, limit
from .. import texture


def output_mode(options, target):
    suffix = target.suffix.lower()
    if options.frame is not None or options.sheet:
        if suffix == ".png":
            return "sheet" if options.sheet else "frame"
    elif suffix == ".gif":
        return "gif"
    elif not suffix:
        return "sequence"
    raise Problem("invalid_output", "单帧或缩略图需 PNG，完整动作需 GIF 或无扩展名的新目录", status=2)


def write_gif(path, frames, fps, warnings):
    # Encode each tick explicitly. Pillow save_all merges repeated frames and
    # can crop transparent frames, which loses the playback frame numbering.
    if fps > 100 or fps < 100 / 65535:
        raise Problem("unsupported_timing", "GIF 帧延时超出 1–65535 厘秒", status=2)
    warnings.append("gif_palette_and_binary_alpha")
    expected = []
    elapsed = 0
    with path.open("xb") as stream:
        for i, image in enumerate(frames):
            end = floor((i + 1) * 100 / fps + 0.5)
            duration = (end - elapsed) * 10
            elapsed = end
            indexed = image.convert("RGB").quantize(colors=255)
            palette = indexed.getpalette()[:765]
            indexed.putpalette(palette + [0] * (768 - len(palette)))
            indexed.paste(255, mask=image.getchannel("A").point(lambda a: 255 if a < 128 else 0))
            indexed.info["transparency"] = 255
            if i == 0:
                header, _ = GifImagePlugin.getheader(indexed, info={"loop": 0, "background": 255})
                stream.writelines(header)
            stream.writelines(GifImagePlugin.getdata(
                indexed, duration=duration, transparency=255, disposal=2, include_color_table=i > 0
            ))
            expected.append((duration, sha256(indexed.convert("RGBA").tobytes()).digest()))
        stream.write(b";")
    with Image.open(path, formats=("GIF",)) as check:
        if check.info.get("loop") != 0 or check.n_frames != len(expected):
            raise Problem("gif_mismatch", "GIF 回读帧数或循环不符")
        for i, (duration, digest) in enumerate(expected):
            check.seek(i)
            if (check.info["duration"] != duration
                    or sha256(check.convert("RGBA").tobytes()).digest() != digest):
                raise Problem("gif_mismatch", "GIF 回读画面或延时不符", frame=i)
    return elapsed * 10


def sheet(path, images, count):
    limit(count, 64, "sheet_tiles")
    columns = ceil(sqrt(count))
    rows = ceil(count / columns)
    canvas = Image.new("RGBA", (columns * 160, rows * 164), "#17212d")
    draw = ImageDraw.Draw(canvas)
    for i, (image, label) in enumerate(images):
        x, y = i % columns * 160, i // columns * 164
        draw.rounded_rectangle((x + 3, y + 3, x + 156, y + 160), 6, fill="#293848")
        image.thumbnail((144, 128), Image.Resampling.LANCZOS)
        canvas.alpha_composite(image, (x + (160 - image.width) // 2, y + (138 - image.height) // 2))
        draw.text((x + 10, y + 139), label[:22], fill="#dbe8fa")
    texture.save_verified(canvas, path)
    return {"width": canvas.width, "height": canvas.height, "columns": columns, "rows": rows}


def write_track(stage, mode, action, numbers, image_at, report, warnings):
    path = stage / "frame.png"
    if mode == "frame":
        texture.save_verified(image_at(numbers[0]), path)
    elif mode == "sequence":
        path = stage / "frames"
        path.mkdir()
        for i in numbers:
            texture.save_verified(image_at(i), path / f"{i:04}.png")
    elif mode == "gif":
        path = stage / "clip.gif"
        frames = (image_at(i) for i in numbers)
        report["duration_ms"] = write_gif(path, frames, action["fps"], warnings)
    else:
        report["frames"] = numbers
        images = ((image_at(i), f"#{i}   {i / action['fps']:.3f} s") for i in numbers)
        report.update(sheet(path, images, len(numbers)))
    return path
