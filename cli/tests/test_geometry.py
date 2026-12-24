"""Small record-level checks for paths impractical to express in Spriter."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox.assets.animation.edit import change_pivot, choose
from dst_toolbox.assets.symbols.pivot import MAX_PIVOT, valid_pivot
from dst_toolbox.errors import Problem


class Geometry(unittest.TestCase):
    def test_only_touched_spans_are_exclusive(self):
        def symbol(key, start):
            frame = dict(vertex_start=start, vertex_count=6, w=4., h=4., x=0., y=0.)
            return {"id": key, "frames": [frame]}

        base = {"names": [{"id": 1, "name": "body"}], "vertices": [[0, 0]] * 12,
                "symbols": [symbol(2, 0), symbol(3, 0), symbol(1, 6)]}
        self.assertEqual(change_pivot(base, ("body", 1, 3), []), 1)
        self.assertEqual(base["vertices"][:6], [[0, 0]] * 6)
        base["symbols"].append(symbol(4, 4))
        with self.assertRaises(Problem):
            change_pivot(base, ("body", 2, 4), [])

    def test_pivot_boundaries(self):
        self.assertTrue(valid_pivot([-MAX_PIVOT, MAX_PIVOT]))
        for x in (MAX_PIVOT + 1, -MAX_PIVOT - 1, float("nan"), float("inf"), False):
            self.assertFalse(valid_pivot([0, x]))

    def test_rename_case_and_facing_zero(self):
        options = SimpleNamespace(animation="old", bank=None, facing=None, rename="IDLE", fps=None, hide_layer=[])
        for mask in (0, 8):
            tracks = [{"name": n, "bank_id": 12, "facing": mask} for n in ("old", "idle")]
            with self.assertRaises(Problem):
                choose({"names": [], "animations": tracks}, options)

    def test_missing_first_time_and_extra_frames(self):
        from dst_toolbox.assets.scml.decompile import align_40fps
        from dst_toolbox.assets.scml.fidelity import Comparison

        clip = ET.fromstring('<animation length="49"><mainline><key/><key time="24"/><key time="49"/></mainline></animation>')
        align_40fps(clip, clip.findall("mainline/key"), 2)
        self.assertEqual(clip.get("length"), "50")
        check = Comparison("test")
        base = {"name": "test", "names": {}, "symbols": []}
        extra = {"id": 1, "frames": [{"framenum": 0}]}
        check.compare_build(base, dict(base, symbols=[extra]), {}, {})
        self.assertIn("frame_interval", check.losses)
        track = dict(name="idle", bank_id=1, bank="test", facing=8, frames=[], frame_count=0, fps=40)
        check.compare_anim({"animations": [track, track]}, {"animations": [track]})
        self.assertIn("duplicate_animation", check.losses)

    def test_object_canvas_override_keeps_pixel_anchor(self):
        from dst_toolbox.assets.scml.source import resize_objects

        root = ET.fromstring('<spriter_data><entity><animation><timeline><key>'
                             '<object folder="2" file="4" pivot_x="0.25" pivot_y="0.50"/>'
                             '<object folder="2" file="4"/>'
                             '</key></timeline></animation></entity></spriter_data>')
        resize_objects(root, {(2, 4): ((16, 24), (32, 48))})
        override, inherited = root.findall(".//object")
        self.assertEqual((float(override.get("pivot_x")), float(override.get("pivot_y"))), (0.125, 0.75))
        self.assertNotIn("pivot_x", inherited.attrib)
        self.assertNotIn("pivot_y", inherited.attrib)
