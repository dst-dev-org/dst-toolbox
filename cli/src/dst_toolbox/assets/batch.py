"""Flat, deterministic texture conversion with one exclusive directory publish."""

from pathlib import Path

from ..errors import Problem, limit
from . import texture
from .files import flat_name, is_link, publish, read_bytes, staging

MAX_BYTES = 128 * 1024 * 1024
MAX_PIXELS = 64 * 1024 * 1024


def plan(directory, to):
    if is_link(directory) or not directory.is_dir():
        raise Problem("input_unavailable", "需要普通输入目录", status=2)
    suffix = ".png" if to == "tex" else ".tex"
    jobs = {}
    for path in directory.iterdir():
        if path.suffix.lower() != suffix:
            continue
        if is_link(path) or not path.is_file():
            raise Problem("unsafe_path", "匹配的输入必须是普通文件")
        flat_name(path.name)
        name = path.stem + "." + to
        key = flat_name(name)
        if key in jobs:
            raise Problem("duplicate_output", "跨平台规范化后输出重名")
        jobs[key] = (path, name)
        limit(len(jobs), 256, "batch_files")
    if not jobs:
        raise Problem("empty_batch", "目录中没有匹配的输入", status=2)
    return [jobs[key] for key in sorted(jobs)]


def run(options, binary):
    if options.to == "png" and (options.compression or options.no_mipmaps):
        raise Problem("invalid_arguments", "压缩和 mip 选项只用于 --to tex", status=2)
    options.compression = options.compression or "dxt5"
    target = Path(options.out)
    jobs = plan(Path(options.file), options.to)
    with staging(target) as stage:
        folder = stage / "results"
        folder.mkdir()
        items = []
        pixels = total = failed = skipped = status = 0
        for i, (source, name) in enumerate(jobs):
            item = {"input": source.name, "output": name, "code": "ok"}
            items.append(item)
            work = stage / str(i)
            work.mkdir()
            try:
                limit(total + source.stat().st_size, MAX_BYTES, "batch_bytes")
                raw = read_bytes(source)
                total += len(raw)
                limit(total, MAX_BYTES, "batch_bytes")
                if options.to == "tex":
                    image = texture.png_image(raw)
                    pixels += image.width * image.height
                    limit(pixels, MAX_PIXELS, "batch_pixels")
                    result, info = texture.encode([image], work, binary, options)
                    result.rename(folder / name)
                else:
                    info = texture.tex_info(raw)
                    top = info["mips"][0]
                    pixels += top["width"] * top["height"]
                    limit(pixels, MAX_PIXELS, "batch_pixels")
                    image = texture.decode(raw, info, work, binary, options.timeout)
                    texture.save_verified(image, folder / name)
                item.update(width=image.width, height=image.height, compression=info["format"],
                            mip_count=info["mip_count"])
            except (Problem, OSError) as exc:
                if isinstance(exc, OSError):
                    exc = Problem("input_unavailable", "文件读写或后端启动失败", status=2)
                item.update(code=exc.code, message=str(exc), details=exc.context)
                failed += 1
                status = max(status, exc.status)
                if exc.context.get("field") in ("batch_bytes", "batch_pixels"):
                    remaining = jobs[i + 1:]
                    skipped = len(remaining)
                    items.extend({"input": path.name, "output": filename, "code": "skipped"}
                                 for path, filename in remaining)
                    break
        report = {"kind": "batch", "to": options.to, "items": items, "count": len(items),
                  "failed": failed, "skipped": skipped, "published": not failed}
        if failed:
            raise Problem("batch_failed", "部分输入转换失败，整批未写出", status=status, **report)
        return report, publish(folder, target), []
