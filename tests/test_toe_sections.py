"""Compare the indexed shoe sections with exhaustive triangle slicing."""
import csv
import math
import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mmd2max import export_obj
from mmd2max.pmx import PMXError
from mmd2max.toe_sections import toe_sections


def exhaustive(pts, faces, ball, ux, uy, t_hi, x_half, z_cap, planes):
    # Reference the original face scan, including the original vertex window.
    ts = [(x - ball[0]) * ux + (y - ball[1]) * uy for x, y, _ in pts]
    selected = [f for f in faces if any(-0.5 <= ts[i] <= t_hi + 0.5 for i in f)]
    sections = []
    for k in range(planes):
        cut = t_hi * k / (planes - 1)
        hits = []
        for i, j, l in selected:
            segment = []
            for a, b in ((i, j), (j, l), (l, i)):
                if ts[a] == ts[b] or (ts[a] - cut) * (ts[b] - cut) > 0:
                    continue
                r = (cut - ts[a]) / (ts[b] - ts[a])
                x, z = (pts[a][d] + (pts[b][d] - pts[a][d]) * r for d in (0, 2))
                if abs(x - ball[0]) <= x_half and z <= z_cap:
                    segment.append((x, z))
            if len(segment) >= 2:
                hits.extend(segment)
        if hits:
            xs, zs = zip(*hits)
            sections.append((cut, min(xs), max(xs), min(zs), max(zs)))
    return sections


class ToeSectionsTest(unittest.TestCase):
    def test_inclusive_endpoints_and_plane_through_vertex(self):
        pts = [(-1, 0, 0), (1, 0, 2), (0, 2, 1)]
        result = toe_sections(pts, [(0, 1, 2)], (0, 0, 0), 0, 1, 2, 1, 2, 3)
        self.assertEqual(result, [(0, -1, 1, 0, 2), (1, -.5, .5, .5, 1.5),
                                  (2, 0, 0, 1, 1)])

    def test_degenerate_and_window_clipped_faces(self):
        # A lone point cannot contribute an extent. A long triangle with no
        # vertex inside the original search window remains excluded.
        pts = [(0, 0, 0), (4, 0, 0), (4, 2, 0),
               (0, -1, 0), (1, 3, 1), (0, 3, 0)]
        args = ((0, 0, 0), 0, 1, 2, 1, 1, 3)
        self.assertEqual(toe_sections(pts, [(0, 1, 2), (3, 4, 5)], *args), [])
        self.assertEqual(toe_sections(pts, [(0, 0, 0), (4, 5, 4)], *args), [])
        self.assertEqual(toe_sections([], [], *args), [])

    def test_random_meshes_and_coincident_planes_match_exhaustive_scan(self):
        rng = random.Random(74)
        for n in range(200):
            pts = [tuple(rng.randint(-8, 8) * .5 for _ in range(3)) for _ in range(21)]
            faces = [tuple(rng.sample(range(len(pts)), 3)) for _ in range(32)]
            ux, uy = ((0, 1), (0, -1), (1, 0), (.6, -.8))[n % 4]
            args = (pts, faces, (.5, -1, 1), ux, uy, (0, 1, 2.5, 4)[n // 4 % 4],
                    1.5, 2.0, (2, 5, 13)[n % 3])
            self.assertEqual(toe_sections(*args), exhaustive(*args), n)

    def test_invalid_sampling_parameters_fail_before_slicing(self):
        for distance, planes in ((1, 1), (1, 0), (-1, 2), (math.inf, 3), (math.nan, 3)):
            with self.assertRaises(ValueError):
                toe_sections([], [], (0, 0, 0), 0, 1, distance, 1, 2, planes)

    def test_sparse_shoe_fallback_and_invalid_axis(self):
        foot = (0, 0, 5)
        ball = (0, -3, 1)
        # PMX points use Y for height.
        with patch.object(export_obj, "_toe_sections", side_effect=AssertionError):
            self.assertIsNone(export_obj._foot_profile([(0, 1, 0)], 1, foot, ball, []))
            self.assertIsNotNone(export_obj._foot_profile([(0, 1, -5)], 1, foot, ball, []))
            with self.assertRaises(PMXError):
                export_obj._foot_profile([], 1, foot, (0, 0, 1), [])

    def test_relocated_toe_is_shared_by_sections_limb_table_and_weights(self):
        for side, x in (("L", 6), ("R", -6)):
            model = SimpleNamespace(bones=[SimpleNamespace(name=s) for s in ("foot", "toe")])
            mapping = {0: f"Bip001 {side} Foot", 1: f"Bip001 {side} Toe0"}
            indices = {0: 0, 1: 1}
            heads = [(x, 0, 6), (x, -9, 1)]
            tails = [(x, -9, 1), (x, -9, 2)]
            vertices, faces = [], []
            # Two flat strips form the upper and lower surfaces of a tiny shoe.
            for z in (0, 3):
                for y in (2, 0, -4, -6, -8, -10, -12):
                    i = len(vertices)
                    vertices.extend([(x - 1.5, z, y), (x + 1.5, z, y)])
                    if y != 2:
                        faces.extend([(i - 2, i - 1, i), (i, i - 1, i + 1)])
            export_obj._relocate_toe_joints(heads, tails, mapping, indices, vertices, 1)
            pivot = heads[1]
            self.assertNotEqual(pivot[1], -9)
            before = list(heads), list(tails), list(vertices)
            args = (model, 1, indices, heads, mapping, vertices, faces)
            with patch.object(export_obj, "_toe_sections", exhaustive):
                expected = export_obj._limb_rows(*args)
            with patch.object(export_obj, "_toe_sections", wraps=toe_sections) as probe:
                rows, count = export_obj._limb_rows(*args)
                self.assertIs(probe.call_args.args[2], pivot)
            self.assertEqual((rows, count), expected)
            self.assertEqual(count, 1)
            row = next(csv.DictReader((s for s in rows if not s.startswith("#")), delimiter="\t"))
            self.assertEqual(row["mode"], "foot")
            self.assertAlmostEqual(float(row["child_y"]), pivot[1], places=6)
            self.assertAlmostEqual(float(row["toe_len"]), 12 + pivot[1], places=6)
            self.assertEqual((heads, tails, vertices), before)
            weights, _ = export_obj._split_toe_weights(
                [[(0, 1.0)]], [(x, pivot[2], pivot[1])], 1, heads, [-1, 0], mapping, indices)
            self.assertEqual(dict(weights[0]), {0: .5, 1: .5})


if __name__ == "__main__":
    unittest.main()
