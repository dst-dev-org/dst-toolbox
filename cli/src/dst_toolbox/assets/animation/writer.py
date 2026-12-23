"""ANIM v4 sprite subset of Klei ExportAnim. See licenses/Klei.txt."""

import struct
from io import BytesIO

from ...errors import Problem
from ..reader import strhash
from ..symbols.bounds import padded
from ..symbols.project import frames

IDENTITY = (1, 0, 0, 1, 0, 0)
DEPTH = -5  # Klei uses index / element_count * 10 - 5.


def frame_boxes(build):
    # The pivot is already part of the BILD vertices. The element itself stays at the origin.
    return {
        (key, frame["framenum"]): padded((frame["x"], frame["y"], frame["w"], frame["h"]))
        for key, frame in frames(build["symbols"])
    }


def encode_tracks(tracks, names):
    """Serialize ordered playback frames from either JSON or sampled Spriter XML."""
    stream = BytesIO()
    ticks = sum(len(t["frames"]) for t in tracks)
    elements = sum(len(f["elements"]) for t in tracks for f in t["frames"])
    stream.write(struct.pack("<4s5I", b"ANIM", 4, elements, ticks, 0, len(tracks)))
    for track in tracks:
        name = track["name"].encode("ascii")
        stream.write(struct.pack("<I", len(name)))
        stream.write(name)
        stream.write(
            struct.pack("<BIfI", track["facing"], track["bank_id"], track["fps"], len(track["frames"]))
        )
        for frame in track["frames"]:
            items = frame["elements"]
            stream.write(struct.pack("<4fII", *frame["bounds"], 0, len(items)))
            for i, item in enumerate(items):
                z = i / len(items) * 10 + DEPTH
                stream.write(
                    struct.pack(
                        "<III7f", item["symbol_id"], item["frame"], item["layer_id"], *item["matrix"], z
                    )
                )
    stream.write(struct.pack("<I", len(names)))
    for key, text in sorted(names.items()):
        value = text.encode("ascii")
        stream.write(struct.pack("<II", key, len(value)))
        stream.write(value)
    return stream.getvalue()


def register(names, value):
    key = strhash(value)
    if names.setdefault(key, value) != value:
        raise Problem("name_collision", "同一名称 ID 对应了不同拼写", symbol_id=key)
    return key


def encode(build, bank, actions):
    if not actions:
        return None
    names = {}
    bank_id = register(names, bank)
    boxes = frame_boxes(build)
    tracks = []
    for action in actions:
        timeline = []
        for key, number in action.frames:
            register(names, build["names"][key])
            item = {"symbol_id": key, "frame": number, "layer_id": key, "matrix": IDENTITY}
            timeline.append({"bounds": boxes[key, number], "elements": [item]})
        tracks.append(
            {
                "name": action.name,
                "bank_id": bank_id,
                "fps": action.fps,
                "facing": action.facing,
                "frames": timeline,
            }
        )
    return encode_tracks(tracks, names)


def verify(anim, build, bank, actions):
    """Compare decoded playback with the manifest, including the order of repeated frames."""
    if not actions and anim is None:
        return []
    if not anim or len(anim["animations"]) != len(actions):
        raise Problem("animation_mismatch", "回读动作数量不一致")
    boxes = frame_boxes(build)
    result = []
    for i, (expected, actual) in enumerate(zip(actions, anim["animations"])):
        if (actual["name"], actual["bank"], actual["fps"], actual["facing"], actual["frame_count"]) != (
            expected.name,
            bank,
            expected.fps,
            expected.facing,
            len(expected.frames),
        ):
            raise Problem("animation_mismatch", "回读动作属性不一致", animation=i)
        for j, ((key, n), frame) in enumerate(zip(expected.frames, actual["frames"])):
            element = {
                "symbol_id": key,
                "frame": n,
                "layer_id": key,
                "matrix": list(IDENTITY),
                "z": DEPTH,
            }
            if (
                frame["events"]
                or frame["elements"] != [element]
                or list(frame["bounds"]) != boxes[key, n]
            ):
                raise Problem("animation_mismatch", "回读播放帧不一致", animation=i, frame=j)
        result.append(
            {
                "name": expected.name,
                "facing": expected.facing,
                "fps": expected.fps,
                "frame_count": len(expected.frames),
                "duration_seconds": len(expected.frames) / expected.fps,
            }
        )
    return result
