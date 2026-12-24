"""Semantic comparison of the selected archive and a real RGBA rebuild of the exported SCML."""

from PIL import ImageChops

from ..symbols.project import frames

EPSILON = 0.001


def near(left, right):
    return len(left) == len(right) and all(abs(x - y) <= EPSILON for x, y in zip(left, right))


def image_loss(old, new):
    if old.size != new.size:
        return "image_pixels"
    if old.tobytes() == new.tobytes():
        return None
    if old.getchannel("A").tobytes() != new.getchannel("A").tobytes():
        return "image_pixels"
    # Ignore only RGB under exactly zero alpha for classification, never for strict mode.
    visible = old.getchannel("A").point([0] + [255] * 255)
    diff = ImageChops.difference(old, new).convert("RGB")
    return (
        "image_pixels" if ImageChops.multiply(diff, visible.convert("RGB")).getbbox() else "hidden_rgb"
    )


class Comparison:
    def __init__(self, project):
        self.project = project
        self.losses = {}
        self.unknown = []
        self.checked_frames = 0
        self.checked_images = 0

    def loss(self, code, **where):
        self.losses.setdefault(code, where)

    def compare_build(self, old, new, images, rebuilt_images):
        if (old["name"], old["names"]) != (new["name"], new["names"]):
            self.loss("build_names")
        current = {(k, f["framenum"]): f for k, f in frames(new["symbols"])}
        for k, f in frames(old["symbols"]):
            key = k, f["framenum"]
            where = {"symbol_id": k, "build_frame": key[1]}
            other = current.pop(key, None)
            if not other or other["duration"] != f["duration"]:
                self.loss("frame_interval", **where)
            if not other:
                continue
            if any(abs(f[field] - other[field]) > EPSILON for field in ("w", "h", "x", "y")):
                self.loss("pivot_or_size", **where)
            if images is not None:
                self.checked_images += 1
                code = image_loss(images[key], rebuilt_images[key])
                if code:
                    self.loss(code, **where)

        if current:
            key, n = next(iter(current))
            self.loss("frame_interval", symbol_id=key, build_frame=n)

    def compare_anim(self, old, new):
        def index(anim):
            tracks = {(a["bank_id"], a["name"], a["facing"]): a for a in anim["animations"]}
            if len(tracks) != len(anim["animations"]):
                self.loss("duplicate_animation")
            return tracks

        before, after = index(old), index(new)
        if before.keys() != after.keys():
            self.loss("bank_name_or_facing")
        for i, (key, action) in enumerate(before.items()):
            other = after.get(key)
            if not other:
                continue
            if action["bank"] != other["bank"]:
                self.loss("bank_spelling", animation=i)
            if (action["fps"], action["frame_count"]) != (other["fps"], other["frame_count"]):
                self.loss("timing", animation=i)
            for j, (left, right) in enumerate(zip(action["frames"], other["frames"])):
                self.checked_frames += 1
                where = {"animation": i, "frame": j}
                if left["events"] != right["events"]:
                    self.loss("events", **where)
                if not near(left["bounds"], right["bounds"]):
                    self.loss("bounds", **where)
                if len(left["elements"]) != len(right["elements"]):
                    self.loss("element_count", **where)
                for n, (a, b) in enumerate(zip(left["elements"], right["elements"])):
                    for field in ("symbol_id", "frame", "layer_id"):
                        if a[field] != b[field]:
                            self.loss("element_" + field, **where, element=n)
                    if not near(a["matrix"], b["matrix"]):
                        self.loss("matrix", **where, element=n)
                    if abs(a["z"] - b["z"]) > EPSILON:
                        self.loss("depth", **where, element=n)
                    if old["names"].get(a["symbol_id"]) != new["names"].get(b["symbol_id"]):
                        self.loss("symbol_spelling", **where, element=n)
                    if old["names"].get(a["layer_id"]) != new["names"].get(b["layer_id"]):
                        self.loss("layer_name", **where, element=n)

    def report(self):
        return {
            "version": 1,
            "kind": "scml",
            "project": self.project,
            "status": "lossy" if self.losses else "unverified" if self.unknown else "verified",
            "losses": [{"code": k, **v} for k, v in self.losses.items()],
            "not_checked": sorted(set(self.unknown)),
            "checked_frames": self.checked_frames,
            "checked_images": self.checked_images,
            "epsilon": EPSILON,
            "image_check": "decoded_rgba_base_mip",
        }
