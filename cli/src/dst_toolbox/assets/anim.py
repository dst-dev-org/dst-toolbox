"""ANIM v4. Elements are stored in draw order. Preserve their original IDs."""

from ..errors import Problem, limit

DIRECTIONS = ("right", "up", "left", "down", "upright", "upleft", "downright", "downleft")


def parse(reader, details):
    version = reader.uint()
    if version != 4:
        reader.warnings.append("unsupported_anim_version")
        return {"version": version}

    elements, frames, events = reader.read("3I")
    count = reader.count("animations", 17, 8192)
    reader.require(17 * count + 40 * elements + 24 * frames + 4 * events)
    limit(elements + frames + events, 250000, "anim_records")
    if details:
        limit(elements + frames + events, 50000, "detail_records")
    animations = []
    referenced = set()
    actual = [0, 0, 0]
    for _ in range(count):
        name = reader.string()
        facing, bank, fps = reader.read("BIf")
        if fps <= 0:
            raise Problem("invalid_fps", "帧率必须为正", animation=len(animations))
        referenced.add(bank)
        size = reader.count("frames", 24, 250000)
        actual[1] += size
        if actual[1] > frames:
            raise Problem("count_mismatch", "帧数超过头部声明")
        timeline = []
        for _ in range(size):
            bounds = reader.read("4f")
            event_count = reader.count("events", 4, 250000)
            actual[2] += event_count
            ids = reader.read(f"{event_count}I")
            referenced.update(ids)
            amount = reader.count("elements", 40, 250000)
            actual[0] += amount
            if actual[0] > elements or actual[2] > events:
                raise Problem("count_mismatch", "元素或事件数超过头部声明")
            ordered = []
            for _ in range(amount):
                symbol, index, layer, *transform = reader.read("III7f")
                referenced.update((symbol, layer))
                element = {"symbol_id": symbol, "frame": index}
                if details:
                    element.update(layer_id=layer, matrix=transform[:6], z=transform[6])
                ordered.append(element)
            timeline.append({"bounds": bounds, "events": ids, "elements": ordered})
        animations.append({
            "name": name, "bank_id": bank, "facing": facing, "fps": fps,
            "directions": [d for i, d in enumerate(DIRECTIONS) if facing & (1 << i)],
            "frame_count": size, "frames": timeline,
        })
    if actual != [elements, frames, events]:
        raise Problem("count_mismatch", "ANIM 汇总计数与记录不符")
    names = reader.names(referenced)
    for action in animations:
        action["bank"] = names.get(action["bank_id"])
    result = {"version": version, "animations": animations, "animation_count": count,
              "element_count": elements, "frame_count": frames, "event_count": events}
    if details:
        result["names"] = names
    return result
