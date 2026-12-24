"""Modern little-endian KTEX. Only read descriptors and account for pixel bytes."""

from ..errors import Problem, limit

FORMATS = {0: "DXT1", 1: "DXT3", 2: "DXT5", 4: "RGBA"}


def parse(reader):
    word = reader.uint()
    if word >> 14 == 0x3FFFF or word >> 20 not in (0, 0xFFF):
        reader.warnings.append("unsupported_ktex_header")
        return {"header": word}
    platform = word & 15
    compression = (word >> 4) & 31
    kind = (word >> 9) & 15
    count = (word >> 13) & 31
    result = {"header": word, "platform": platform, "compression": compression,
              "texture_type": kind, "mip_count": count, "flags": (word >> 18) & 3}
    if platform not in (0, 12) or kind != 1 or compression not in FORMATS:
        reader.warnings.append("unsupported_ktex_format")
        return result
    if not count:
        raise Problem("invalid_mip_count", "纹理至少需要一层 mip")
    result["format"] = FORMATS[compression]
    mips = []
    offset = reader.offset + 10 * count
    for level in range(count):
        width, height, pitch, size = reader.read("HHHI")
        if not width or not height:
            raise Problem("invalid_dimensions", "纹理尺寸必须为正", mip=level)
        limit(width * height, 67108864, "pixels")
        if level:
            prev = mips[-1]
            w, h = prev["width"], prev["height"]
            if (w == h == 1 or (width, height) != (max(1, w // 2), max(1, h // 2))):
                raise Problem("invalid_mip_dimensions", "相邻 mip 尺寸不匹配", mip=level)
        if compression == 4:
            stride, rows = width * 4, height
        else:
            block_bytes = 8 if compression == 0 else 16
            stride, rows = ((width + 3) // 4) * block_bytes, (height + 3) // 4
        if pitch != stride or size != stride * rows:
            raise Problem("invalid_mip_layout", "mip 行距或数据长度不匹配", mip=level,
                          expected_pitch=stride, expected_size=stride * rows)
        mips.append({"width": width, "height": height, "pitch": pitch,
                     "size": size, "offset": offset})
        offset += size
    reader.require(offset - reader.offset)
    reader.offset = offset
    reader.finish()
    result["mips"] = mips
    return result
