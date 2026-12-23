"""Independent fixtures for offsets, texture orientation and triangle topology."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dst_toolbox.assets.symbols.mesh import rectangles
from dst_toolbox.errors import Problem


class Geometry(unittest.TestCase):
    def setUp(self):
        # 5x3, pivot (1.5, 3.25). Draw [1,4) x [0,2) from page pixels [2,5) x [1,3).
        self.frame = {"x": 1.0, "y": -1.75, "w": 5.0, "h": 3.0, "vertex_start": 0, "vertex_count": 6}
        a = (-0.5, -3.25, 0.0, 0.25, 0.75, 0.0)
        b = (2.5, -3.25, 0.0, 0.625, 0.75, 0.0)
        c = (-0.5, -1.25, 0.0, 0.25, 0.25, 0.0)
        d = (2.5, -1.25, 0.0, 0.625, 0.25, 0.0)
        self.quad = [a, b, c, b, d, c]

    def test_hand_calculated(self):
        self.assertEqual(
            rectangles(self.frame, self.quad, [(8, 4)]),
            [{"page": 0, "source": [2, 1, 5, 3], "box": [1, 0, 4, 2]}],
        )

    def test_reject_unproven_geometry(self):
        for reason, vertices in {
            "mirrored": [(x, y, z, 1 - u, v, p) for x, y, z, u, v, p in self.quad],
            "scaled": [(x, y, z, u / 2, v, p) for x, y, z, u, v, p in self.quad],
            "degenerate": self.quad[:3] * 2,
            "wrong_shared_edge": self.quad[:3] + [self.quad[i] for i in (0, 1, 4)],
            "mixed_pages": self.quad[:5] + [(*self.quad[5][:5], 1.0)],
            "overlap": self.quad * 2,
            "empty": [],
        }.items():
            with self.subTest(reason=reason), self.assertRaises(Problem) as cm:
                rectangles(dict(self.frame, vertex_count=len(vertices)), vertices, [(8, 4), (8, 4)])
            self.assertEqual((cm.exception.status, cm.exception.code), (2, "unsupported_mesh"))
