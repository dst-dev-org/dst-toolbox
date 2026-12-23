"""Lossless binary records are separate from the simple animation manifest."""

import json
from zipfile import ZipFile

from samples import anim, build, complete
from test_texture import ConversionCase


class Binary(ConversionCase):
    def binary(self, op, source, target, *extra, status=0):
        return self.call("assets", "binary", op, source, "--out", target, *extra,
                         backend=None, status=status)

    def test_roundtrip(self):
        raw = anim(table=False)
        for i, data in enumerate([anim(), raw, raw + bytes(4), build(intervals=((0, 2), (3, 1)))]):
            (self.cwd / "source.bin").write_bytes(data)
            self.binary("export", "source.bin", f"{i}.json")
            self.binary("import", f"{i}.json", f"{i}.bin")
            self.assertEqual((self.cwd / f"{i}.bin").read_bytes(), data)

    def test_only_selected_member_changes(self):
        (self.cwd / "a.zip").write_bytes(complete())
        self.binary("export", "a.zip", "a.json", "--kind", "anim")
        path = self.cwd / "a.json"
        doc = json.loads(path.read_bytes())
        frame = doc["animations"][0]["frames"][0]
        frame["elements"][0]["z"] = -0.125
        path.write_text(json.dumps(doc))
        self.binary("import", path, "b.zip", "--base", "a.zip")
        with ZipFile(self.cwd / "a.zip") as a, ZipFile(self.cwd / "b.zip") as b:
            for name in a.namelist():
                self.assertEqual(a.read(name) == b.read(name), name != "anim.bin")
        self.binary("export", "b.zip", "b.json", "--kind", "anim")
        self.assertEqual(doc, json.loads((self.cwd / "b.json").read_bytes()))
        frame["elements"][0]["frame"] = 999
        path.write_text(json.dumps(doc))
        self.binary("import", path, "bad.zip", "--base", "a.zip", status=1)
        self.assertFalse((self.cwd / "bad.zip").exists())

    def test_invalid_records(self):
        (self.cwd / "b.bin").write_bytes(build())
        self.binary("export", "b.bin", "b.json")
        doc = json.loads((self.cwd / "b.json").read_bytes())
        for changed in [dict(doc, extra=0), dict(doc, vertices=[]), dict(doc, names={}),
                        dict(doc, vertices=[[1, 2, 3, 4, 5, float("inf")]])]:
            (self.cwd / "bad.json").write_text(json.dumps(changed))
            self.binary("import", "bad.json", "bad.bin", status=1)
            self.assertFalse((self.cwd / "bad.bin").exists())
