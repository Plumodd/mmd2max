"""Synthetic five-finger rigs exercise the dynamic fit without a PMX file or Max."""
import math
import random
import unittest
from types import SimpleNamespace as Node
from unittest.mock import patch

from mmd2max import hand_weights as hand


def rig(side="L", *, adjust=None, omit=(), scale=1.):
    points = {"Hand": (-4., 0., 0.), "Finger0": (-2., -1., -1.), "Finger01": (0., -2., -1.5)}
    for d in range(1, 5):
        points[f"Finger{d}"] = (0., .7*(d-1), 0.)
        points[f"Finger{d}1"] = (3., .7*(d-1), 0.)
    points.update(adjust or {})
    sign = 1 if side == "L" else -1
    heads = [(sign*x*scale, y*scale, z*scale) for x, y, z in points.values()]
    mapping = {i+100: f"Bip001 {side} {name}" for i, name in enumerate(points) if name not in omit}
    remap = {i: i-100 for i in mapping}
    return heads, mapping, remap


def mesh(side="L", name="手", english="Hands", *, pair=(3, 5), offset=0., **kwargs):
    heads, mapping, remap = rig(side, **kwargs)
    positions, faces, weights = [], [], []
    for y in range(4):
        for x in range(8):
            # The PMX y and z axes are interchanged on export.
            positions.append((offset+(1 if side == "L" else -1)*x*.07, .55, .22+y*.08))
            w = .18+.08*x + (.1 if (x+y)%2 else -.1)
            weights.append([(0, .1), (pair[0], w), (pair[1], .9-w)])
            if x and y:
                k = y*8+x
                faces.extend([(k-9, k-8, k), (k, k-1, k-9)])
    model = Node(vertices=[Node(deform_type="BDEF4") for _ in positions], morphs=[],
                 materials=[Node(name=name, name_en=english, index_count=3*len(faces))])
    result, _ = hand.relax_knuckle_weights(
        model, faces, positions, weights, heads, mapping, remap, 1., list(range(len(positions))))
    return weights, result, positions, faces


def strain(weights, positions, faces):
    """Mean squared edge strain when the left index finger bends by 60 degrees."""
    rest = [(x, y, z) for x, z, y in positions]
    posed = []
    sine = math.sin(math.radians(60))
    for row, (x, y, z) in zip(weights, rest):
        w = dict(row)[3]
        posed.append((x+w*(sine*z-.5*x), y, z-w*(sine*x+.5*z)))
    edges = {tuple(sorted((a, b))) for f in faces for a, b in zip(f, f[1:]+f[:1])}
    return sum((math.dist(posed[i], posed[j])/math.dist(rest[i], rest[j])-1)**2
               for i, j in edges)/len(edges)


class GripRefinement(unittest.TestCase):
    def test_five_finger_axis_follows_palm_on_either_side(self):
        for scale in (.04, 1., 8.):
            for side in "LR":
                heads, mapping, remap = rig(side, scale=scale)
                _, roots, axes = hand._links(mapping, remap, heads, side)
                self.assertEqual(axes.keys(), roots.keys())
                for i, axis in axes.items():
                    self.assertAlmostEqual(math.hypot(*axis), 1.)
                    # A positive rotation must carry each PIP toward the thumb side.
                    distal = hand._diff(heads[i+1], heads[i])
                    self.assertAlmostEqual(hand._dot(axis, distal), 0.)
                    self.assertLess(hand._cross(axis, distal)[2], 0.)

    def test_missing_finger_or_collapsed_segment_disables_updates(self):
        for opts in (dict(omit=["Hand"]), dict(omit=["Finger0"]),
                     dict(omit=["Finger4", "Finger41"]), dict(omit=["Finger21"]),
                     dict(adjust={"Finger11": (0., 0., 0.)})):
            with self.subTest(**opts):
                original, result, _, _ = mesh(**opts)
                self.assertEqual(original, result)

    def test_ambiguous_palm_falls_back_to_topology(self):
        for opts in (dict(omit=["Finger01"]), dict(adjust={"Finger12": (4., 0., 0.)}),
                     dict(adjust={"Finger0": (-2., -1., 0.)}),
                     dict(adjust={"Finger0": (-2., -1., .00001)}),
                     dict(adjust={"Finger0": (-2., -1., float("nan"))}),
                     dict(adjust={"Finger01": (0., -2., 1.5)}),
                     dict(adjust={"Finger0": (-2., -1., 1.), "Finger01": (0., -2., 1.5)}),
                     dict(adjust={"Hand": (-2., -1., -1.)}),
                     dict(adjust={"Finger2": (0., 0., 0.)}),
                     dict(adjust={"Finger21": (3., .7, 2.2)}),
                     dict(adjust={"Finger21": (.01, 2., 0.)}),
                     dict(adjust={"Finger41": (3., 0., 0.)})):
            with self.subTest(**opts):
                heads, mapping, remap = rig(**opts)
                self.assertFalse(hand._links(mapping, remap, heads, "L")[2])
                with patch.object(hand, "_refine_flexion", side_effect=lambda rows, *_: rows):
                    original, smoothed, _, _ = mesh(**opts)
                _, result, _, _ = mesh(**opts)
                self.assertEqual(smoothed, result)
                if opts.get("omit") == ["Finger01"]:
                    self.assertNotEqual(original, result)

    def test_complete_long_fingers_and_two_link_thumb_are_supported(self):
        tips = {f"Finger{d}2": (4., .7*(d-1), 0.) for d in range(1, 5)}
        heads, mapping, remap = rig(adjust=tips)
        self.assertEqual(len(hand._links(mapping, remap, heads, "L")[2]), 4)
        # A remap may have no surviving target, or point at an unrelated bone.
        remap[102] = -1
        self.assertFalse(hand._links(mapping, remap, heads, "L")[2])
        remap[102] = 1
        self.assertFalse(hand._links(mapping, remap, heads, "L")[2])
        remap[103] = len(heads)
        self.assertIsNone(hand._links(mapping, remap, heads, "L"))

    def test_flexion_preserves_weight_support_and_reduces_strain(self):
        original, result, points, triangles = mesh()
        with patch.object(hand, "_refine_flexion", side_effect=lambda rows, *_: rows):
            _, smoothed, _, _ = mesh()
        self.assertLess(strain(result, points, triangles), strain(smoothed, points, triangles))
        _, mirrored, _, _ = mesh("R")
        for old, new, opposite in zip(original, result, mirrored):
            self.assertEqual(dict(old).keys(), dict(new).keys())
            self.assertAlmostEqual(sum(dict(new).values()), 1., places=9)
            for k, w in new:
                self.assertGreater(w, 0.)
                self.assertLessEqual(abs(w-dict(old)[k]), .0800001)
                self.assertAlmostEqual(w, dict(opposite)[k], places=9)

    def test_projection_redistributes_after_saturation(self):
        row = {1: .2, 2: .3, 3: .5}
        bounds = {1: (.19, .2), 2: (.22, .38), 3: (.42, .58)}
        result = hand._project_step(row, bounds, {1: (-5., 1.), 2: (1., 1.), 3: (-1., 1.)})
        self.assertAlmostEqual(result[1], .2)
        self.assertAlmostEqual(result[2], .275)
        self.assertAlmostEqual(result[3], .525)

    def test_projection_stays_normalized_at_fixed_boundaries(self):
        rng = random.Random(145)
        for count in (2, 3):
            for _ in range(100):
                values = [rng.random() for _ in range(count)]
                row = {i: x/sum(values) for i, x in enumerate(values)}
                limits = {k: (max(1.e-8, v-.08), min(1., v+.08)) for k, v in row.items()}
                if rng.random() < .5:
                    limits[0] = row[0], row[0]
                slopes = {k: (rng.uniform(-100., 100.), rng.uniform(1., 200.)) for k in row}
                out = hand._project_step(row, limits, slopes)
                self.assertEqual(row.keys(), out.keys())
                self.assertAlmostEqual(sum(out.values()), 1., places=9)
                for k, v in out.items():
                    self.assertTrue(limits[k][0] <= v <= limits[k][1])
                    self.assertLessEqual(abs(row[k]-v), .02500001)

    def test_skin_label_cannot_override_hardware_or_unknown_material(self):
        for name, english in (("肌肤", "Armor"), ("硬甲手套", "Hands"), ("手环", "Skin"),
                              ("外套扣", "Gloves"), ("Skin_Decal", "Hands"),
                              ("手套", "Skin"), ("肌膚", "Gloves"), ("其余", "Hands"),
                              ("身体", ""), ("皮肤装饰", "Skin")):
            with self.subTest(name=name, english=english):
                original, result, _, _ = mesh(name=name, english=english)
                self.assertEqual(original, result)

    def test_skin_material_only_changes_nearby_knuckle_influences(self):
        original, hands, _, _ = mesh()
        self.assertNotEqual(original, hands)
        for name in ("肌", "肌肤", "肌膚", "皮肤", "皮膚", "Skin"):
            with self.subTest(name=name):
                _, skin, _, _ = mesh(name=name, english="Skin")
                self.assertEqual(hands, skin)
        for opts in (dict(offset=30.), dict(pair=(4, 6)), dict(pair=(3, 7))):
            with self.subTest(**opts):
                old, new, _, _ = mesh(name="肌", english="Skin", **opts)
                self.assertEqual(old, new)

    def test_incomplete_or_corrupt_material_ranges_are_skipped(self):
        faces = [(0, 1, 2)]
        points = [(0., 0., 0.), (1., 0., 0.), (0., 1., 0.)]
        for count in (-3, 0, 2, 6):
            mat = Node(name="肌肤", name_en="Skin", index_count=count)
            self.assertEqual(hand._hand_ranges([mat], faces, points), ([], set()))


if __name__ == "__main__":
    unittest.main()
