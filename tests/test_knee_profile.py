"""Regression tests with a closed knee tube, separated UVs, overlays and helper weights."""
from copy import deepcopy
import math
from types import SimpleNamespace as NS
import unittest

from mmd2max.knee_driver import KneeDriver
from mmd2max.knee_profile import knee_profile_updates


_HEIGHTS = (3.4, 2.2, 1.2, .6, .18, -.18, -.6, -1.2, -2.2, -3.4)
_N = 12
_SIZE = _N * len(_HEIGHTS)
_MID = _N * 4


def _append_point(plan, point, row):
    plan.vert_remap.append(len(plan.positions))
    plan.positions.append(point)
    plan.deform.append(row)
    kind = ("BDEF1", "BDEF2", "BDEF4")[len(row) - 1]
    plan.model.vertices.append(NS(deform_type=kind, weights=[((4, 8, 10, 11)[b], w) for b, w in row]))


def _tube(names=("腿",), scale=1., helper=False):
    plan = NS(
        model=NS(materials=[], morphs=[], vertices=[NS(deform_type="SDEF")]),
        positions=[], faces=[], deform=[], scale=scale, vert_remap=[-1],
        biped_mapping={4: "Bip001 L Thigh", 8: "Bip001 L Calf", 10: "Bip001 L Foot"},
        old_to_new={4: 0, 8: 1, 10: 2, 11: 3},
        heads=[(0., 0., z * scale) for z in (20., 10., 0., 10.)],
        knee_drivers={3: KneeDriver(0, 1, 2, .5)} if helper else {})
    for name in names:
        start = len(plan.faces)
        for k, z in enumerate(_HEIGHTS):
            offset = len(plan.positions)
            for i in range(_N):
                a = math.tau * i / _N
                xyz = 1.1 * math.cos(a), 10. + z, 1.1 * math.sin(a)
                major = int(z < 0.)
                if abs(z) > .75:
                    row = [(major, 1.)]
                else:
                    row = [(major, .7 if helper else .85), (1 - major, .15)]
                    if helper:
                        row.append((3, .15))
                _append_point(plan, xyz, row)
                if k:
                    a, b = offset + i, offset + (i + 1) % _N
                    plan.faces.extend(((a - _N, a, b), (b, b - _N, a - _N)))
        plan.model.materials.append(NS(name=name, name_en="", diffuse=(1., 1., 1., 1.),
                                       index_count=3 * (len(plan.faces) - start)))
    return plan


def _bend(plan, i, updates, dq, angle):
    # DQ and LBS on a shared pivot, viewed in the angular bisector frame.
    _, z, y = plan.positions[i]
    z -= 10
    row = dict(updates.get(i, plan.deform[i]))
    h = row.get(3, 0.)
    t = 2 * row.get(1, 0.) + h - 1.
    r = math.radians(angle / 2.)
    phi = 2 * math.atan2(t * math.sin(r / 2), h + (1 - h) * math.cos(r / 2))
    q = dq.get(i, 0.)
    c = (1 - q) * (h + (1 - h) * math.cos(r)) + q * math.cos(phi)
    s = (1 - q) * t * math.sin(r) + q * math.sin(phi)
    return c * y - s * z, s * y + c * z


class KneeProfileTests(unittest.TestCase):
    def assertSkipped(self, plan):
        self.assertEqual(knee_profile_updates(plan), ({}, {}, []))

    def test_bend_preserves_patella_and_unfolds_the_back(self):
        for helper in (False, True):
            plan = _tube(helper=helper)
            original = deepcopy(plan)
            edits, dq, regions = knee_profile_updates(plan)
            self.assertEqual(plan, original)
            self.assertEqual(len(regions), 1)
            r = regions[0]
            self.assertEqual((r.side, r.thigh, r.calf, r.foot, r.materials), ("L", 0, 1, 2, (0,)))
            self.assertEqual((r.pivot, r.axis, r.up, r.back), ((0, 0, 10), (1, 0, 0), (0, 0, 1), (0, 1, 0)))
            self.assertAlmostEqual(r.radius, 1.1)
            self.assertEqual(r.length, 10.)
            self.assertEqual(set(r.vertices), set(range(_N, _SIZE - _N)))
            self.assertTrue(any(len(plan.deform[i]) == 1 and len(row) > 1 for i, row in edits.items()))
            self.assertTrue(set(edits) <= set(r.vertices))
            self.assertTrue(set(dq) <= set(r.vertices))
            for i, row in edits.items():
                self.assertTrue(all(0 < v <= 1 for _, v in row))
                self.assertAlmostEqual(sum(v for _, v in row), 1)
                self.assertEqual(dict(row).get(3), dict(plan.deform[i]).get(3))
            self.assertTrue(all(0 < v <= 1 for v in dq.values()))
            self.assertGreater(dq[_MID + 9], dq[_MID + 3])
            for angle in (55, 75, 90):
                back = [_bend(plan, j + 3, edits, dq, angle)[1] for j in range(0, _SIZE, _N)]
                self.assertTrue(all(a > b for a, b in zip(back, back[1:])))
                self.assertLess(_bend(plan, _MID + 3, {}, {}, angle)[1],
                                _bend(plan, _MID + 3 + _N, {}, {}, angle)[1])
                self.assertLess(_bend(plan, _MID + 9, edits, dq, angle)[0], -1.03)

    def test_only_a_trusted_matching_half_angle_driver_is_preserved(self):
        for drivers in ({}, {3: KneeDriver(0, 1, 2, .4)}, {3: KneeDriver(0, 1, 1, .5)},
                        {3: KneeDriver(1, 0, 2, .5)}, {0: KneeDriver(0, 1, 2, .5)},
                        {3: KneeDriver(0, 1, 2, .5), 4: KneeDriver(0, 1, 2, .5)}):
            plan = _tube(helper=True)
            plan.knee_drivers = drivers
            self.assertSkipped(plan)

    def test_two_identical_surfaces_stay_coincident_and_rigid_island_is_ignored(self):
        for names in (("体2", "袜+"), ("体", "肌"), ("Skin", "Tights")):
            plan = _tube(names, helper=True)
            for p in ((.4, 8.9, 1.4), (.3, 8.7, 1.5), (.4, 8.6, 1.4)):
                _append_point(plan, p, [(1, 1.)])
            plan.faces.append(tuple(range(2 * _SIZE, 2 * _SIZE + 3)))
            plan.model.materials[-1].index_count += 3
            edits, dq, regions = knee_profile_updates(plan)
            self.assertEqual(regions[0].materials, (0, 1))
            self.assertLess(max(regions[0].vertices), 2 * _SIZE)
            self.assertIn(_MID, edits)
            for i in range(_SIZE):
                self.assertEqual(edits.get(i), edits.get(i + _SIZE))
                self.assertEqual(dq.get(i), dq.get(i + _SIZE))

    def test_overlays_require_identical_triangles_and_original_weights(self):
        for case in ("incomplete", "different weights", "shifted", "extra face"):
            with self.subTest(case=case):
                plan = _tube(("体", "肌"))
                if case == "incomplete":
                    plan.faces.pop()
                    plan.model.materials[-1].index_count -= 3
                elif case == "different weights":
                    plan.deform[_MID] = [(0, .8), (1, .2)]
                elif case == "shifted":
                    x, y, z = plan.positions[_MID]
                    plan.positions[_MID] = x, y, z + 1e-7
                else:
                    plan.faces.append(plan.faces[-1])
                    plan.model.materials[-1].index_count += 3
                self.assertSkipped(plan)

    def test_uv_seam_must_share_both_inputs_and_solution(self):
        plan = _tube()
        _append_point(plan, plan.positions[_MID], list(reversed(plan.deform[_MID])))
        n = next(i for i, f in enumerate(plan.faces) if _MID in f)
        plan.faces[n] = tuple(_SIZE if i == _MID else i for i in plan.faces[n])
        edits, dq, _ = knee_profile_updates(plan)
        self.assertEqual(edits[_SIZE], edits[_MID])
        self.assertEqual(dq[_SIZE], dq[_MID])
        plan.deform[_SIZE] = [(1, 1.)]
        self.assertSkipped(plan)

    def test_protected_vertices_unrelated_weights_and_bad_geometry(self):
        for case in ("SDEF", "QDEF", "morph", "unmapped", "foot", "open", "bad face", "thin", "off axis"):
            with self.subTest(case=case):
                plan = _tube()
                if case in ("SDEF", "QDEF"):
                    plan.model.vertices[_MID + 1].deform_type = case
                elif case == "morph":
                    plan.model.morphs = [NS(morph_type=1, items=[(_MID + 1, (1., 0., 0.))])]
                elif case == "unmapped":
                    plan.old_to_new.pop(10)
                elif case == "foot":
                    plan.deform[_MID] = [(2, 1.)]
                elif case == "open":
                    plan.faces.pop(_MID)
                    plan.model.materials[0].index_count -= 3
                elif case == "bad face":
                    plan.faces[_MID] = (_MID, _MID + 1, -1)
                elif case == "thin":
                    plan.positions = [(x * .2, y, z * .2) for x, y, z in plan.positions]
                else:
                    plan.positions = [(x + 1.3, y, z) for x, y, z in plan.positions]
                self.assertSkipped(plan)

    def test_ambiguous_skin_and_unpaired_garments_are_protected(self):
        for names in (("体",), ("袜+",), ("裤",), ("护膝",), ("腿带",), ("",), ("袜", "tights"),
                      ("体2", "腿", "袜+"), ("皮肤", "金属扣")):
            with self.subTest(names=names):
                self.assertSkipped(_tube(names))
        plan = _tube()
        mat = plan.model.materials[0]
        mat.name_en = "Armor"
        self.assertSkipped(plan)
        mat.name_en = "Leg"
        mat.diffuse = (1, 1, 1, .8)
        self.assertSkipped(plan)
        mat.diffuse = (1, 1, 1, 1)
        mat.index_count -= 1
        self.assertSkipped(plan)

    def test_scale_and_enumeration_independence(self):
        edits, dq, _ = knee_profile_updates(_tube())
        for scale in (.01, 30.):
            plan = _tube(scale=scale)
            plan.faces.reverse()
            result, blend, _ = knee_profile_updates(plan)
            self.assertEqual(set(edits), set(result))
            self.assertEqual(set(dq), set(blend))
            for i in edits:
                self.assertAlmostEqual(dict(edits[i]).get(0, 0.), dict(result[i]).get(0, 0.))
            for i in dq:
                self.assertAlmostEqual(dq[i], blend[i])

    def test_already_gentle_gradient_is_left_untouched(self):
        plan = _tube()
        for i, (_, h, _) in enumerate(plan.positions):
            w = min(1., max(0., .5 - .24 * (h - 10)))
            plan.deform[i] = [(b, v) for b, v in ((0, 1. - w), (1, w)) if v > 0]
        self.assertSkipped(plan)
