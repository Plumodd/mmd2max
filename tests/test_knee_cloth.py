"""Contact between an open trouser hem and a closed calf band on the same leg."""
from copy import deepcopy
import math
from types import SimpleNamespace as NS
import unittest

from mmd2max.knee_cloth import knee_cloth_binding, knee_cloth_offsets
from mmd2max.knee_profile import KneeRegion


_N = 16


def _point(p, pos, bone):
    i = len(p.positions)
    p.positions.append(pos)
    p.deform.append([(bone, 1.)])
    p.vert_remap.append(i)
    p.model.vertices.append(NS(deform_type="BDEF1", weights=[(bone, 1.)]))
    return i


def _tube(p, name, rings, bone, closed=False):
    start = len(p.faces)
    offset = len(p.positions)
    for k, (rx, ry, z) in enumerate(rings):
        for j in range(_N):
            theta = j * math.tau / _N
            _point(p, (rx * math.cos(theta), z, ry * math.sin(theta)), bone)
        if k or closed:
            for j in range(_N):
                prev = offset + ((k - 1) % len(rings)) * _N
                curr = offset + k * _N
                a, b = prev + j, prev + (j + 1) % _N
                c, d = curr + j, curr + (j + 1) % _N
                p.faces.extend(((a, b, d), (a, d, c)))
    p.model.materials.append(NS(name=name, name_en="", diffuse=(1., 1., 1., 1.),
                               index_count=3 * (len(p.faces) - start)))
    return offset + _N // 4


def _case(scale=1.):
    model = NS(materials=[], vertices=[NS(deform_type="SDEF")], morphs=[])
    p = NS(scale=scale, model=model, positions=[], faces=[], deform=[], vert_remap=[-1])
    skin = _tube(p, "腿", ((.92, 1.55, -2.55), (.92, 1.45, -1.), (.92, 1.1, -.15)), 1)
    r = KneeRegion("L", 0, 1, 2, (0., 0., 0.), (1., 0., 0.), (0., 0., 1.), (0., 1., 0.),
                   scale, 9. * scale, tuple(range(_N * 3)), (0,))
    top = _tube(p, "裤", ((1.6, 2.14, 2.75), (1.6, 2.14, 4.)), 0)
    band = _tube(p, "腿带", ((.97, 1.65, -2.55), (.97, 1.65, -3.),
                            (.94, 1.61, -3.), (.94, 1.61, -2.55)), 1, closed=True)
    body = {skin: (0., -.4 * scale, .15 * scale), skin + _N: (0., -.08 * scale, .1 * scale)}
    return p, r, body, top, band


class KneeClothTests(unittest.TestCase):
    def test_dynamic_clearance_and_no_early_garment_drift(self):
        p, r, body, top, band = _case()
        before = deepcopy((p, body))
        b = knee_cloth_binding(p, r)
        self.assertAlmostEqual(180. - b.angle_sum, 109., delta=2.)
        self.assertEqual(knee_cloth_offsets(p, r, 0, body), {})
        self.assertEqual(knee_cloth_offsets(p, r, 120, {}), {})
        for angle in (30, 55, 75, 90):
            changes = knee_cloth_offsets(p, r, angle, body, binding=b)
            self.assertTrue(changes.keys() <= body.keys())
            self.assertEqual(changes[min(body)], (0., 0., 0.))
            self.assertNotIn(max(body), changes)
        for angle in (115, 130):
            edits = knee_cloth_offsets(p, r, angle, body, binding=b)
            self.assertEqual(edits, knee_cloth_offsets(p, r, angle, body))
            # The posterior surfaces move away from each other in the bisector frame.
            def height(i, sign, use_offset):
                _, z, y = p.positions[i]
                _, dy, dz = edits[i] if use_offset else (0., 0., 0.)
                a = math.radians(angle / 2)
                return (z + dz) * math.cos(a) + sign * (y + dy) * math.sin(a)

            self.assertLess(height(top, -1, False), height(band, 1, False))
            self.assertGreater(height(top, -1, True), height(top, -1, False))
            self.assertLess(height(band, 1, True), height(band, 1, False))
            for i in (top, band):
                _, z, y = p.positions[i]
                dx, dy, dz = edits[i]
                self.assertEqual(dx, 0.)
                self.assertAlmostEqual(math.hypot(y, z), math.hypot(y + dy, z + dz))
            self.assertNotIn(top + _N // 2, edits)
            self.assertNotIn(band + _N // 2, edits)
        self.assertEqual((p, body), before)

    def test_uv_seam_follows_both_sides_or_is_rejected(self):
        p, r, body, _, band = _case()
        duplicate = _point(p, p.positions[band], 1)
        i = next(i for i, f in enumerate(p.faces) if band in f)
        p.faces[i] = tuple(duplicate if j == band else j for j in p.faces[i])
        edits = knee_cloth_offsets(p, r, 130, body)
        self.assertEqual(edits[band], edits[duplicate])
        p.deform[duplicate] = [(2, 1.)]
        self.assertIsNone(knee_cloth_binding(p, r))

    def test_ambiguous_material_hidden_layer_and_protected_rows_do_not_bind(self):
        for problem in ("leggings", "belt", "conflict", "alpha", "morph", "source", "unknown seam",
                        "open band", "mixed", "extra band", "range"):
            with self.subTest(problem=problem):
                p, r, body, top, band = _case()
                _, shorts, cuff = p.model.materials
                if problem == "leggings":
                    shorts.name = "长裤"
                elif problem == "belt":
                    cuff.name = "金属扣"
                elif problem == "conflict":
                    cuff.name_en = "Armor"
                elif problem == "alpha":
                    shorts.diffuse = (1., 1., 1., .6)
                elif problem == "morph":
                    p.model.morphs.append(NS(morph_type=1, items=[(band + 1, (0., 1., 0.))]))
                elif problem == "source":
                    p.model.vertices[band + 1].deform_type = "BDEF2"
                elif problem == "unknown seam":
                    _point(p, p.positions[top], 0)
                elif problem == "open band":
                    p.faces.pop()
                    cuff.index_count -= 3
                elif problem == "mixed":
                    p.deform[top] = [(0, .8), (2, .2)]
                elif problem == "extra band":
                    _tube(p, "腿带2", ((1., 1.68, -2.55), (1., 1.68, -3.),
                                    (.95, 1.63, -3.), (.95, 1.63, -2.55)), 1, closed=True)
                else:
                    cuff.index_count += 1
                self.assertIsNone(knee_cloth_binding(p, r))
                self.assertEqual(knee_cloth_offsets(p, r, 130, body), {})

    def test_small_side_clip_and_unrelated_bones_stay_fixed(self):
        p, r, body, top, band = _case()
        clip = _tube(p, "腿带2", ((.1, .12, -2.55), (.1, .12, -3.),
                                (.08, .1, -3.), (.08, .1, -2.55)), 1, closed=True)
        for i in range(clip - _N // 4, len(p.positions)):
            x, z, y = p.positions[i]
            p.positions[i] = x + .95, z, y + .3
        foreign = min(body) + 1
        p.deform[foreign] = [(3, 1.)]
        body[foreign] = (0., .1, .2)
        edits = knee_cloth_offsets(p, r, 130, body)
        self.assertTrue({top, band} <= edits.keys())
        self.assertNotIn(foreign, edits)
        self.assertLess(max(edits), clip - _N // 4)

    def test_scale_and_indices_are_local_to_the_correct_leg(self):
        p, r, body, _, _ = _case()
        binding = knee_cloth_binding(p, r)
        expected = knee_cloth_offsets(p, r, 130, body)
        other = KneeRegion("R", 4, 5, 6, r.pivot, r.axis, r.up, r.back, 1., 9., r.vertices, r.materials)
        self.assertEqual(knee_cloth_offsets(p, other, 130, body, binding=binding), {})
        self.assertIsNone(knee_cloth_binding(p, other))
        for scale in (.01, 10.):
            p, r, body, _, _ = _case(scale)
            actual = knee_cloth_offsets(p, r, 130, body)
            self.assertEqual(actual.keys(), expected.keys())
            for i, vector in actual.items():
                for value, unit in zip(vector, expected[i]):
                    self.assertAlmostEqual(value, scale * unit)
